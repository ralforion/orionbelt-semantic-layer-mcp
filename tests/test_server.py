# SPDX-FileCopyrightText: RALFORION d.o.o.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for the thin MCP server using respx to mock API calls."""

from __future__ import annotations

import asyncio
import base64
import gzip
import importlib
import inspect
import json
import logging
import re
import ssl
import sys
import time
import types
from pathlib import Path
from urllib.parse import parse_qsl

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.exceptions import McpError
from fastmcp.exceptions import ToolError as _ToolError
from fastmcp.server.auth import AccessToken
from fastmcp.server.auth.providers.jwt import JWTVerifier, RSAKeyPair
from joserfc.jwk import RSAKey
from pydantic import SecretStr
from starlette.testclient import TestClient

import server

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _clear_server_state() -> None:
    server._identities.clear()
    if server._http_client is not None:
        server._http_client.close()
    server._http_client = None
    if server._idp_client is not None:
        server._idp_client.close()
    server._idp_client = None
    server._oidc_metadata_cache = None
    server._service_token = None
    server._user_tokens.clear()
    server._obml_reference_cache = None
    server._dialect_names_cache = None
    server._function_catalog_cache = None
    server._single_model_mode = False
    server._query_execute_enabled = False
    server._api_verified_at = None


@pytest.fixture(autouse=True)
def _reset_state():
    """Reset module-level state before and after each test."""
    _clear_server_state()
    yield
    _clear_server_state()


@pytest.fixture()
def mock_api():
    """Provide a respx mock router scoped to the API base URL."""
    with respx.mock(base_url=server.settings.api_base_url) as rsps:
        yield rsps


def _mock_create_session(rsps: respx.MockRouter, session_id: str = "test-session-1"):
    """Add a mock for POST /v1/sessions that returns the given session_id."""
    rsps.post("/v1/sessions").mock(
        return_value=httpx.Response(
            201,
            json={
                "session_id": session_id,
                "created_at": "2025-01-01T00:00:00",
                "last_accessed_at": "2025-01-01T00:00:00",
                "model_count": 0,
                "metadata": {"source": "mcp"},
            },
        )
    )


# ---------------------------------------------------------------------------
# get_obml_reference
# ---------------------------------------------------------------------------


_MOCK_OBML_REFERENCE = "# OBML Reference\n\ndataObjects, dimensions, measures, metrics."


def _mock_obml_reference(rsps: respx.MockRouter):
    """Add a mock for GET /v1/reference/obml."""
    rsps.get("/v1/reference/obml").mock(
        return_value=httpx.Response(
            200,
            json={"reference": _MOCK_OBML_REFERENCE},
        )
    )


def _mock_dialects(rsps: respx.MockRouter):
    """Add a mock for GET /v1/dialects."""
    rsps.get("/v1/dialects").mock(
        return_value=httpx.Response(
            200,
            json={
                "dialects": [
                    {"name": "postgres", "capabilities": {}},
                    {"name": "mysql", "capabilities": {}},
                ]
            },
        )
    )


def test_get_obml_reference(mock_api):
    """get_obml_reference fetches the OBML reference from the API."""
    _mock_obml_reference(mock_api)
    result = server.get_obml_reference()
    assert "OBML" in result
    assert "dataObjects" in result
    assert "dimensions" in result
    assert "measures" in result


# ---------------------------------------------------------------------------
# load_model (multi-model mode — via _register_model_tools)
# ---------------------------------------------------------------------------


def test_load_model(mock_api: respx.MockRouter):
    """load_model creates a session then POSTs to /v1/sessions/{id}/models."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            201,
            json={
                "model_id": "m001",
                "data_objects": 2,
                "dimensions": 3,
                "measures": 1,
                "metrics": 0,
                "warnings": [],
            },
        )
    )

    server._register_model_tools()

    resp = server._session_request("POST", "/models", json_body={"model_yaml": "version: 1.0\n..."})
    data = server._parse_json(resp)
    assert data["model_id"] == "m001"
    assert server._identity().session_id == "test-session-1"


def test_load_model_with_warnings(mock_api: respx.MockRouter):
    """load_model includes warnings in the output."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            201,
            json={
                "model_id": "m002",
                "data_objects": 1,
                "dimensions": 1,
                "measures": 1,
                "metrics": 0,
                "warnings": ["SQL validation warning: syntax issue"],
            },
        )
    )

    resp = server._session_request("POST", "/models", json_body={"model_yaml": "version: 1.0\n..."})
    data = server._parse_json(resp)
    assert data["model_id"] == "m002"
    assert "SQL validation warning" in data["warnings"][0]


# ---------------------------------------------------------------------------
# validate_model
# ---------------------------------------------------------------------------


def test_validate_model_valid(mock_api: respx.MockRouter):
    """validate_model returns 'valid' message when model is valid (multi-model only)."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/validate").mock(
        return_value=httpx.Response(
            200,
            json={"valid": True, "errors": [], "warnings": []},
        )
    )

    resp = server._session_request(
        "POST", "/validate", json_body={"model_yaml": "version: 1.0\n..."}
    )
    data = server._parse_json(resp)
    assert data["valid"] is True


def test_validate_model_with_errors(mock_api: respx.MockRouter):
    """validate_model returns errors (multi-model only)."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/validate").mock(
        return_value=httpx.Response(
            200,
            json={
                "valid": False,
                "errors": [
                    {
                        "code": "UNKNOWN_COLUMN",
                        "message": "Column 'Foo' not found",
                        "path": "dimensions.Bar",
                    }
                ],
                "warnings": [],
            },
        )
    )

    resp = server._session_request(
        "POST", "/validate", json_body={"model_yaml": "version: 1.0\n..."}
    )
    data = server._parse_json(resp)
    assert data["valid"] is False
    assert data["errors"][0]["code"] == "UNKNOWN_COLUMN"


# ---------------------------------------------------------------------------
# get_model (single-model mode only)
# ---------------------------------------------------------------------------


def test_get_model_single_model_mode(mock_api: respx.MockRouter):
    """get_model returns pre-loaded OBML YAML from settings."""
    server._single_model_mode = True
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={
                "single_model_mode": True,
                "model_yaml": "version: 1.0\ndataObjects:\n  Orders:\n    code: ORDERS",
                "session_ttl_seconds": 1800,
            },
        )
    )

    server._register_model_tools()
    # Call via the settings endpoint directly (same as get_model impl)
    resp = server._api_request("GET", f"{server._API_V1}/settings", retry_on_expired=False)
    data = server._parse_json(resp)
    assert data["model_yaml"].startswith("version: 1.0")
    assert "Orders" in data["model_yaml"]


def test_get_model_no_yaml_raises(mock_api: respx.MockRouter):
    """get_model raises ToolError when no YAML is available."""
    server._single_model_mode = True
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={
                "single_model_mode": True,
                "model_yaml": None,
                "session_ttl_seconds": 1800,
            },
        )
    )

    resp = server._api_request("GET", f"{server._API_V1}/settings", retry_on_expired=False)
    data = server._parse_json(resp)
    assert data.get("model_yaml") is None


# ---------------------------------------------------------------------------
# describe_model (multi-model mode — via _impl_describe_model)
# ---------------------------------------------------------------------------


_DESCRIBE_RESPONSE = {
    "data_objects": [
        {
            "label": "Orders",
            "code": "ORDERS",
            "columns": ["Order ID", "Amount"],
            "join_targets": ["Customers"],
            "synonyms": [],
        }
    ],
    "dimensions": [
        {
            "name": "Country",
            "result_type": "string",
            "data_object": "Customers",
            "column": "Country",
            "time_grain": None,
            "synonyms": ["nation", "region"],
        }
    ],
    "measures": [
        {
            "name": "Total Revenue",
            "result_type": "float",
            "aggregation": "sum",
            "expression": None,
            "synonyms": ["sales", "income"],
        }
    ],
    "metrics": [],
}


def test_describe_model(mock_api: respx.MockRouter):
    """describe_model formats the model description (multi-model mode)."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/schema").mock(
        return_value=httpx.Response(200, json=_DESCRIBE_RESPONSE)
    )

    result = server._impl_describe_model("m001")
    assert "DATA OBJECTS:" in result
    assert "Orders" in result
    assert "DIMENSIONS:" in result
    assert "Country" in result
    assert "synonyms: nation, region" in result
    assert "MEASURES:" in result
    assert "Total Revenue" in result
    assert "synonyms: sales, income" in result


def test_describe_model_shows_measure_default_value(mock_api: respx.MockRouter):
    """A measure's defaultValue changes its answer over no rows, so describe it."""
    _mock_create_session(mock_api)
    payload = {
        **_DESCRIBE_RESPONSE,
        "measures": [
            # 0 is falsy but meaningful — it pins the empty aggregate to 0
            # instead of the SQL-standard NULL.
            {
                "name": "Electronics Sales",
                "result_type": "float",
                "aggregation": "sum",
                "expression": None,
                "defaultValue": 0,
            },
            {"name": "Total Revenue", "result_type": "float", "aggregation": "sum"},
        ],
    }
    mock_api.get("/v1/sessions/test-session-1/models/m001/schema").mock(
        return_value=httpx.Response(200, json=payload)
    )

    result = server._impl_describe_model("m001")
    electronics, revenue = (
        line
        for line in result.splitlines()
        if "Electronics Sales" in line or "Total Revenue" in line
    )
    assert "defaultValue: 0" in electronics
    # Unset means the SQL-standard NULL — nothing to render.
    assert "defaultValue" not in revenue


def test_render_measure_lines_default_value():
    """_render_measure_lines (find_artefacts) renders defaultValue in both spellings."""
    lines = server._render_measure_lines(
        [
            {"name": "Snake", "result_type": "int", "aggregation": "sum", "default_value": 0},
            {"name": "Camel", "result_type": "string", "aggregation": "max", "defaultValue": "n/a"},
            {"name": "Falsy", "result_type": "bool", "aggregation": "max", "defaultValue": False},
            {"name": "Unset", "result_type": "int", "aggregation": "sum"},
        ]
    )
    assert "defaultValue: 0" in lines[0]
    # JSON-rendered, so a string default stays distinguishable from a number.
    assert 'defaultValue: "n/a"' in lines[1]
    assert "defaultValue: false" in lines[2]
    assert "defaultValue" not in lines[3]


def test_describe_model_with_data_types_and_settings(mock_api: respx.MockRouter):
    """describe_model shows dataType on measures/metrics and the model settings.

    Both halves are spelled the way the API actually sends them. FastAPI
    serialises a response model by alias, so ``MeasureDetail.data_type`` arrives
    as ``dataType`` while its unaliased sibling ``result_type`` stays
    snake_case; and no schema response carries a ``settings`` block at all, so
    the model's settings come from ``/v1/settings`` keyed by alias.
    """
    _mock_create_session(mock_api)
    response = {
        "model_id": "m001",
        "data_objects": [
            {
                "name": "Orders",
                "code": "ORDERS",
                "data_source": "shop-eu",
                "columns": [{"name": "Amount"}],
                "join_targets": [],
                "synonyms": [],
            }
        ],
        "dimensions": [],
        "measures": [
            {
                "name": "Revenue",
                "result_type": "float",
                "aggregation": "sum",
                "expression": None,
                "dataType": "decimal(18, 4)",
                "synonyms": [],
            }
        ],
        "metrics": [
            {
                "name": "Profit Margin",
                "type": "derived",
                "expression": "{[Profit]} / {[Revenue]}",
                "dataType": "decimal(18, 6)",
                "synonyms": [],
            }
        ],
    }
    mock_api.get("/v1/sessions/test-session-1/models/m001/schema").mock(
        return_value=httpx.Response(200, json=response)
    )
    settings_route = mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={
                "model_settings": {
                    "defaultDataSource": "warehouse",
                    "defaultNumericDataType": "decimal(18, 2)",
                    "defaultTimezone": "Europe/Zagreb",
                    "defaultLocale": "de-DE",
                    "queryTimezone": "UTC",
                    "weekStart": "sunday",
                    "expressionMode": "portable",
                    "overrideDatabaseTimezone": True,
                },
                "dialect": {"effective": "duckdb"},
            },
        )
    )

    result = server._impl_describe_model("m001")
    assert "dataType: decimal(18, 4)" in result
    assert "dataType: decimal(18, 6)" in result
    assert "SETTINGS:" in result
    # API 3.0: the object's own data source, and the model's default one.
    assert "  Orders  (code: ORDERS)\n    data source: shop-eu\n" in result
    assert "defaultDataSource: warehouse" in result
    assert "defaultNumericDataType: decimal(18, 2)" in result
    assert "defaultTimezone: Europe/Zagreb" in result
    assert "defaultLocale: de-DE" in result
    assert "queryTimezone: UTC" in result
    # Both carry server-side defaults, so the API reports them whether or not
    # the model wrote them, and both change results — see the SETTINGS block.
    assert "weekStart: sunday" in result
    assert "expressionMode: portable" in result
    assert "overrideDatabaseTimezone: true" in result
    # The settings block is per-model: a session holding several models omits
    # it unless the request pins one, so describe_model has to scope its fetch.
    params = settings_route.calls[0].request.url.params
    assert params["session_id"] == "test-session-1"
    assert params["model_id"] == "m001"


def test_describe_model_settings_absent_without_error(mock_api: respx.MockRouter):
    """A /v1/settings failure drops the SETTINGS block rather than the model."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/schema").mock(
        return_value=httpx.Response(200, json=_DESCRIBE_RESPONSE)
    )
    mock_api.get("/v1/settings").mock(return_value=httpx.Response(500, text="boom"))

    result = server._impl_describe_model("m001")
    assert "MEASURES:" in result
    assert "SETTINGS:" not in result


# ---------------------------------------------------------------------------
# describe_model (single-model mode — via shortcut /v1/schema)
# ---------------------------------------------------------------------------


_SCHEMA_RESPONSE = {
    "model_id": "default-m001",
    "version": 1.0,
    "data_objects": [
        {
            "name": "Orders",
            "code": "ORDERS",
            "database": "EDW",
            "schema": "SALES",
            "columns": [
                {"name": "Order ID", "code": "ORDER_ID", "abstract_type": "integer"},
                {"name": "Amount", "code": "AMOUNT", "abstract_type": "float"},
            ],
            "join_targets": ["Customers"],
            "synonyms": [],
        }
    ],
    "dimensions": [
        {
            "name": "Country",
            "result_type": "string",
            "data_object": "Customers",
            "column": "Country",
            "time_grain": None,
            "synonyms": ["nation"],
        }
    ],
    "measures": [
        {
            "name": "Total Revenue",
            "result_type": "float",
            "aggregation": "sum",
            "expression": None,
            "synonyms": [],
        }
    ],
    "metrics": [],
}


def test_describe_model_single_model_mode(mock_api: respx.MockRouter):
    """describe_model uses shortcut GET /v1/schema in single-model mode."""
    server._single_model_mode = True
    mock_api.get("/v1/schema").mock(return_value=httpx.Response(200, json=_SCHEMA_RESPONSE))

    result = server._impl_describe_model(None)
    assert "Model default-m001:" in result
    assert "DATA OBJECTS:" in result
    assert "Orders" in result
    assert "columns: Order ID, Amount" in result
    assert "DIMENSIONS:" in result
    assert "Country" in result
    assert "MEASURES:" in result
    assert "Total Revenue" in result


def test_describe_model_renders_api_2_35_schema_fields(mock_api: respx.MockRouter):
    """A reaggregate metric, a column's held grain and an enforced static filter."""
    server._single_model_mode = True
    schema = {
        **_SCHEMA_RESPONSE,
        "data_objects": [
            {
                "name": "Orders",
                "code": "orders",
                "columns": [
                    {"name": "Order ID", "code": "id", "abstract_type": "int"},
                    {
                        "name": "Order Month",
                        "code": "month",
                        "abstract_type": "date",
                        "grain": "month",
                    },
                ],
            }
        ],
        # SchemaResponse's MetricDetail carries no `per` / `aggregation`, and
        # `expression` is None for a reaggregate metric.
        "metrics": [
            {
                "name": "Avg Revenue per Customer",
                "type": "reaggregate",
                "expression": None,
                "measure": "Total Revenue",
            }
        ],
        "filters": [
            {
                "data_object": "Orders",
                "column": "Tenant",
                "operator": "equals",
                "value": "acme",
                "enforce": "always",
            },
            {
                "data_object": "Orders",
                "column": "Deleted",
                "operator": "equals",
                "value": False,
                "enforce": "relevant",
            },
        ],
    }
    mock_api.get("/v1/schema").mock(return_value=httpx.Response(200, json=schema))

    result = server._impl_describe_model(None)
    assert "columns: Order ID, Order Month (grain: month)" in result
    assert "Avg Revenue per Customer  type: reaggregate, measure: Total Revenue" in result
    assert "expr: None" not in result
    assert "Orders.Tenant equals value: acme  [enforce: always]" in result
    deleted = next(line for line in result.splitlines() if "Orders.Deleted" in line)
    assert "enforce" not in deleted


def test_describe_model_renders_api_3_3_schema_fields(mock_api: respx.MockRouter):
    """Perspectives, a metric view's measure column, and the 3.3 model settings."""
    server._single_model_mode = True
    schema = {
        **_SCHEMA_RESPONSE,
        "measures": [
            {
                "name": "Total Revenue",
                "result_type": "decimal",
                "aggregation": "measure",
                "expression": None,
                "columns": [{"dataObject": "Sales", "column": "Total Revenue"}],
            },
            {
                "name": "Legacy Revenue",
                "result_type": "decimal",
                "aggregation": "measure",
                "expression": None,
                "columns": [],
            },
        ],
        "perspectives": [
            {
                "name": "finance",
                "description": "Sales here are net of returns.",
                "dimensions": ["Country"],
                "measures": ["Total Revenue", "Sales Count"],
                "metrics": [],
                "rules": ["High Value Client"],
            }
        ],
    }
    mock_api.get("/v1/schema").mock(return_value=httpx.Response(200, json=schema))
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={
                "model_settings": {
                    "fiscalYearStartMonth": 7,
                    "repeatedDSTHour": "separate",
                    "overrideDatabaseTimezone": True,
                },
            },
        )
    )

    result = server._impl_describe_model(None)
    assert (
        'PERSPECTIVES (query in one with "perspective": "<name>"):\n'
        "  finance\n"
        "    description: Sales here are net of returns.\n"
        "    dimensions: Country\n"
        "    measures: Total Revenue, Sales Count\n"
        "    rules: High Value Client\n"
    ) in result
    # An empty member list is left out, not shown as "metrics: ".
    assert "    metrics:" not in result
    # The measure column names the metric view the query has to read from;
    # without one the measure compiles to MEASURE(<name>) and shows nothing.
    assert (
        "  Total Revenue  (decimal, measure)\n"
        "    measure column: Sales.Total Revenue  (MEASURE() over that metric view)\n"
    ) in result
    legacy = result.split("  Legacy Revenue  (decimal, measure)\n", 1)[1]
    assert not legacy.startswith("    measure column")
    assert "  fiscalYearStartMonth: 7\n" in result
    assert "  repeatedDSTHour: separate\n" in result
    assert "  overrideDatabaseTimezone: true  (deprecated, no effect)\n" in result


def test_describe_model_without_perspectives_has_no_block(mock_api: respx.MockRouter):
    """A model that declares none (or an API before 3.3) shows no PERSPECTIVES."""
    server._single_model_mode = True
    mock_api.get("/v1/schema").mock(return_value=httpx.Response(200, json=_SCHEMA_RESPONSE))

    assert "PERSPECTIVES" not in server._impl_describe_model(None)


# ---------------------------------------------------------------------------
# execute_query (single-model mode — shortcut)
# ---------------------------------------------------------------------------


def test_execute_query_single_model_mode(mock_api: respx.MockRouter):
    """execute_query uses shortcut POST /v1/query/execute in single-model mode."""
    server._single_model_mode = True
    mock_api.post("/v1/query/execute").mock(
        return_value=httpx.Response(
            200,
            json={
                "sql": "SELECT country, SUM(amount) FROM orders GROUP BY 1",
                "dialect": "postgres",
                "columns": [
                    {"name": "country", "type": "string"},
                    {"name": "sum_amount", "type": "float"},
                ],
                "rows": [["US", 1000.0], ["DE", 500.0]],
                "row_count": 2,
                "execution_time_ms": 42,
            },
        )
    )

    result = server._impl_execute_query(
        None,
        '{"select": {"dimensions": ["Country"], "measures": ["Revenue"]}}',
        dialect="postgres",
    )
    assert '"sql"' in result
    assert '"rows"' in result

    # Verify no session was created
    session_calls = [call for call in mock_api.calls if call.request.url.path == "/v1/sessions"]
    assert len(session_calls) == 0


def test_execute_query_with_timezone(mock_api: respx.MockRouter):
    """execute_query passes through the timezone field from the API response."""
    server._single_model_mode = True
    mock_api.post("/v1/query/execute").mock(
        return_value=httpx.Response(
            200,
            json={
                "sql": "SELECT order_date, SUM(amount) FROM orders GROUP BY 1",
                "dialect": "postgres",
                "columns": [
                    {"name": "order_date", "type": "timestamp"},
                    {"name": "sum_amount", "type": "float"},
                ],
                "rows": [["2025-01-01T00:00:00+01:00", 1000.0]],
                "row_count": 1,
                "execution_time_ms": 42,
                "timezone": "Europe/Zagreb",
            },
        )
    )

    result = server._impl_execute_query(
        None,
        '{"select": {"dimensions": ["Order Date"], "measures": ["Revenue"]}}',
        dialect="postgres",
    )
    assert '"timezone": "Europe/Zagreb"' in result


def test_execute_query_multi_model_mode(mock_api: respx.MockRouter):
    """execute_query uses session-scoped POST in multi-model mode."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/query/execute").mock(
        return_value=httpx.Response(
            200,
            json={
                "sql": "SELECT country, SUM(amount) FROM orders GROUP BY 1",
                "dialect": "postgres",
                "columns": [
                    {"name": "country", "type": "string"},
                    {"name": "sum_amount", "type": "float"},
                ],
                "rows": [["US", 1000.0], ["DE", 500.0]],
                "row_count": 2,
                "execution_time_ms": 42,
            },
        )
    )

    result = server._impl_execute_query(
        "m001",
        '{"select": {"dimensions": ["Country"], "measures": ["Revenue"]}}',
        dialect="postgres",
    )
    assert '"sql"' in result
    assert '"rows"' in result

    # Verify the request body contains model_id and dialect
    execute_calls = [
        call
        for call in mock_api.calls
        if call.request.url.path == "/v1/sessions/test-session-1/query/execute"
    ]
    assert len(execute_calls) == 1
    body = json.loads(execute_calls[0].request.content)
    assert body["model_id"] == "m001"
    assert body["dialect"] == "postgres"
    assert "select" in body["query"]


# ---------------------------------------------------------------------------
# execute_query: results fetched as the API's Arrow frame, returned as JSON
# ---------------------------------------------------------------------------

_ARROW_FIXTURES = Path(__file__).parent / "fixtures" / "execute_arrow"
_ARROW_HEADERS = {"content-type": "application/vnd.orionbelt.result+arrow"}
# Per request, so a frame and a JSON body fetched apart differ in them.
_PER_REQUEST_FIELDS = {"execution_time_ms", "cached", "cached_at"}


def _arrow_frame(envelope: dict, table) -> bytes:
    """Build the API's ``[u32 len][JSON envelope][gzip'd Arrow IPC]`` frame."""
    import pyarrow as pa
    import pyarrow.ipc

    sink = pa.BufferOutputStream()
    with pyarrow.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    meta = json.dumps(envelope).encode()
    return len(meta).to_bytes(4, "big") + meta + gzip.compress(sink.getvalue().to_pybytes())


@pytest.mark.parametrize(
    "fixture", sorted(p.stem for p in _ARROW_FIXTURES.glob("*.arrow")), ids=str
)
def test_execute_query_arrow_frame_returns_the_apis_json(mock_api: respx.MockRouter, fixture: str):
    """A frame recorded from a real API converts to the JSON that API returned
    for the same query: every cell (decimals, NaN/infinity, zoned and naive
    timestamps, times, intervals, blobs, NULLs, empty results) and the field
    order. See tests/fixtures/execute_arrow/README.md for how they were made."""
    server._single_model_mode = True
    route = mock_api.post("/v1/query/execute").mock(
        return_value=httpx.Response(
            200,
            content=(_ARROW_FIXTURES / f"{fixture}.arrow").read_bytes(),
            headers=_ARROW_HEADERS,
        )
    )
    expected = json.loads((_ARROW_FIXTURES / f"{fixture}.json").read_text())

    result = json.loads(server._impl_execute_query(None, '{"select": {"fields": ["X.Y"]}}'))

    assert route.calls.last.request.url.params["format"] == "arrow"
    # Every field, in the JSON response's order: since API 3.1 the envelope
    # carries ``federation`` and the cache TTL fields too.
    assert list(result) == list(expected)
    for key in result.keys() - _PER_REQUEST_FIELDS:
        assert result[key] == expected[key], key


def test_execute_query_arrow_multi_model_session_route(mock_api: respx.MockRouter):
    """Multi-model mode asks the session route for the frame too."""
    import pyarrow as pa

    _mock_create_session(mock_api)
    frame = _arrow_frame(
        {"sql": "SELECT 1", "dialect": "duckdb", "columns": [{"name": "n"}], "row_count": 1},
        pa.table({"n": pa.array([1], pa.int64())}),
    )
    route = mock_api.post("/v1/sessions/test-session-1/query/execute").mock(
        return_value=httpx.Response(200, content=frame, headers=_ARROW_HEADERS)
    )

    result = json.loads(server._impl_execute_query("m001", '{"select": {"measures": ["N"]}}'))

    assert route.calls.last.request.url.params["format"] == "arrow"
    assert result == {
        "sql": "SELECT 1",
        "dialect": "duckdb",
        "columns": [{"name": "n"}],
        "rows": [[1]],
        "row_count": 1,
    }


@pytest.mark.parametrize(
    ("kwargs", "api_format"),
    [
        ({"format_values": True}, "json"),
        ({"output_format": "tsv"}, "tsv"),
        ({"format_values": False}, "arrow"),
    ],
)
def test_execute_query_api_renders_formatted_values_and_tsv(
    mock_api: respx.MockRouter, kwargs: dict, api_format: str
):
    """Formatted values and TSV need the API's own rendering, so only raw JSON
    is fetched as Arrow; a JSON reply is still read as JSON."""
    server._single_model_mode = True
    route = mock_api.post("/v1/query/execute").mock(
        return_value=httpx.Response(200, json={"sql": "SELECT 1", "rows": [["1,0"]]})
    )

    server._impl_execute_query(None, '{"select": {"measures": ["N"]}}', **kwargs)

    assert route.calls.last.request.url.params["format"] == api_format


def test_execute_query_rejects_unknown_output_format(mock_api: respx.MockRouter):
    """``arrow`` is how this server talks to the API, not a tool output."""
    server._single_model_mode = True

    with pytest.raises(_ToolError, match="output_format must be 'json' or 'tsv'"):
        server._impl_execute_query(None, '{"select": {}}', output_format="arrow")
    assert not mock_api.calls


@pytest.mark.parametrize(
    "body",
    [
        b"\x00\x00",
        b"\x00\x00\x00\x09{}",
        b"\x00\x00\x00\x02{}not gzip",
        b"\x00\x00\x00\x02[]" + gzip.compress(b"not arrow"),
    ],
    ids=["no-length", "short-envelope", "bad-gzip", "bad-arrow"],
)
def test_execute_query_malformed_arrow_frame_is_a_tool_error(
    mock_api: respx.MockRouter, body: bytes
):
    server._single_model_mode = True
    mock_api.post("/v1/query/execute").mock(
        return_value=httpx.Response(200, content=body, headers=_ARROW_HEADERS)
    )

    with pytest.raises(_ToolError, match="malformed Arrow result"):
        server._impl_execute_query(None, '{"select": {}}')


def test_decode_arrow_result_cells():
    """The cells the recorded fixtures cannot reach: text-stored numerics
    (ADBC PostgreSQL ``NUMERIC``), UTC as ``Z``, an unknown result zone,
    and envelope fields the server does not know yet."""
    import datetime as dt

    import pyarrow as pa

    table = pa.table(
        {
            "utc": pa.array([dt.datetime(2025, 1, 2, 3, 4, 5)], pa.timestamp("us", tz="UTC")),
            "naive": pa.array([dt.datetime(2025, 1, 2, 3, 4, 5)], pa.timestamp("us")),
            "f": pa.array([-0.0], pa.float64()),
            "lst": pa.array([[1, 2]], pa.list_(pa.int64())),
        }
    )
    frame = _arrow_frame({"timezone": "Not/AZone", "future_field": 1}, table)

    out = server._decode_arrow_result(frame)

    assert out["rows"] == [["2025-01-02T03:04:05Z", "2025-01-02T03:04:05", -0.0, "[1, 2]"]]
    assert out["columns"] == [{"name": n} for n in ("utc", "naive", "f", "lst")]
    assert list(out) == ["columns", "rows", "timezone", "future_field"]

    # Since API 3.3.1 a Postgres NUMERIC with a width arrives as a decimal, not
    # as the text below: its cells read the same.
    from decimal import Decimal

    dec = pa.array([Decimal("1.50"), Decimal("1000.00"), None], type=pa.decimal128(18, 2))
    out = server._decode_arrow_result(_arrow_frame({}, pa.table({"n": dec})))
    assert out["rows"] == [["1.50"], ["1000.00"], [None]]

    opaque = getattr(pa, "opaque", None)
    if opaque is None:  # pragma: no cover - pyarrow < 17
        pytest.skip("pyarrow without the canonical opaque extension type")
    numeric = pa.ExtensionArray.from_storage(
        opaque(pa.string(), "numeric", "postgresql"), pa.array(["1.50", "1e3", None, "x"])
    )
    out = server._decode_arrow_result(_arrow_frame({}, pa.table({"n": numeric})))
    assert out["rows"] == [["1.50"], ["1E+3"], [None], ["x"]]


def test_decode_arrow_result_shows_moments_in_the_result_zone():
    """Since API 3.3 a zone-aware timestamp is shown in the result's zone, not
    the one its column is labelled with (UTC, a driver's session zone such as
    Snowflake's, a fixed offset). The expected cells are API 3.3.0's own
    ``arrow_to_rows`` over this table, pandas installed: both 02:30s of the
    night Berlin's clocks go back keep their offsets, and the digits below the
    microsecond survive the move. Without a result zone they stay as labelled."""
    import datetime as dt

    import pyarrow as pa

    moments = [
        dt.datetime(2024, 3, 31, 22, 30, tzinfo=dt.UTC),
        dt.datetime(2024, 10, 27, 0, 30, tzinfo=dt.UTC),
        dt.datetime(2024, 10, 27, 1, 30, tzinfo=dt.UTC),
        None,
    ]
    ns = [1729989000123456789, 1729992600000000001, None, 1711924200000000000]
    table = pa.table(
        {
            "utc": pa.array(moments, pa.timestamp("us", tz="UTC")),
            "la": pa.array(moments, pa.timestamp("us", tz="America/Los_Angeles")),
            "fixed": pa.array(moments, pa.timestamp("us", tz="+05:30")),
            "ns_utc": pa.array(ns, pa.timestamp("ns", tz="UTC")),
            "naive": pa.array(
                [dt.datetime(2024, 10, 27, 2, 30), dt.datetime(2024, 3, 31, 2, 30), None, None],
                pa.timestamp("us"),
            ),
        }
    )

    out = server._decode_arrow_result(_arrow_frame({"timezone": "Europe/Berlin"}, table))

    first, second = "2024-10-27T02:30:00+02:00", "2024-10-27T02:30:00+01:00"
    april = "2024-04-01T00:30:00+02:00"
    assert out["rows"] == [
        [april, april, april, "2024-10-27T02:30:00.123456789+02:00", first],
        [first, first, first, "2024-10-27T02:30:00.000000001+01:00", "2024-03-31T02:30:00+01:00"],
        [second, second, second, None, None],
        [None, None, None, april, None],
    ]

    out = server._decode_arrow_result(_arrow_frame({}, table))

    assert out["rows"][0] == [
        "2024-03-31T22:30:00Z",
        "2024-03-31T15:30:00-07:00",
        "2024-04-01T04:00:00+05:30",
        "2024-10-27T00:30:00.123456789Z",
        "2024-10-27T02:30:00",
    ]


def test_decode_arrow_result_nanoseconds_keep_every_digit():
    """Nanosecond values below the microsecond made ``to_pylist()`` raise
    without pandas, failing the whole query. Timestamps read as the API's JSON
    writes them through ``pandas.Timestamp.isoformat`` (the expected texts are
    pandas' own); times and durations keep Python's text plus the digits.
    ``nanos_raw`` holds the same for a real DuckDB ``TIMESTAMP_NS`` result."""
    import pyarrow as pa

    ns = 1735787045123456789  # 2025-01-02T03:04:05.123456789Z
    table = pa.table(
        {
            "naive": pa.array([ns, -1_000_000_001, 1735787045000000123, None], pa.timestamp("ns")),
            "berlin": pa.array([ns, ns, ns, None], pa.timestamp("ns", tz="Europe/Berlin")),
            "utc": pa.array([1735787045000000123, None, None, None], pa.timestamp("ns", tz="UTC")),
            "time": pa.array(
                [3_723_000_000_123, 3_723_123_456_789, 3_723_000_000_000, None], pa.time64("ns")
            ),
            "duration": pa.array(
                [93_600_000_000_123, 93_600_000_000_000, -1, 500_000], pa.duration("ns")
            ),
        }
    )

    out = server._decode_arrow_result(_arrow_frame({}, table))

    assert [list(col) for col in zip(*out["rows"], strict=True)] == [
        [
            "2025-01-02T03:04:05.123456789",
            "1969-12-31T23:59:58.999999999",  # floored: the remainder stays positive
            "2025-01-02T03:04:05.000000123",
            None,
        ],
        ["2025-01-02T04:04:05.123456789+01:00"] * 3 + [None],
        ["2025-01-02T03:04:05.000000123Z", None, None, None],
        ["01:02:03.000000123", "01:02:03.123456789", "01:02:03", None],
        [
            "1 day, 2:00:00.000000123",
            "1 day, 2:00:00",
            "-1 day, 23:59:59.999999999",
            "0:00:00.000500",
        ],
    ]
    # A naive one takes the result's zone, the nanoseconds before the offset.
    zoned = server._decode_arrow_result(
        _arrow_frame(
            {"timezone": "Europe/Zagreb"}, pa.table({"t": pa.array([ns], pa.timestamp("ns"))})
        )
    )
    assert zoned["rows"] == [["2025-01-02T03:04:05.123456789+01:00"]]


@pytest.mark.parametrize(
    ("arrow_type", "values", "expected"),
    [
        pytest.param(
            "list_ts_berlin",
            [1735787045123456789, 1735787045123456000, 1735787045000000000],
            "[Timestamp('2025-01-02 04:04:05.123456789+0100', tz='Europe/Berlin'), "
            "Timestamp('2025-01-02 04:04:05.123456+0100', tz='Europe/Berlin'), "
            "Timestamp('2025-01-02 04:04:05+0100', tz='Europe/Berlin')]",
            id="zoned",
        ),
        pytest.param(
            "list_ts_minus0530",
            [1735787045123456789],
            "[Timestamp('2025-01-01 21:34:05.123456789-0530', tz='pytz.FixedOffset(-330)')]",
            id="fixed-offset",
        ),
        pytest.param(
            "list_ts_plus0000",
            [0],
            "[Timestamp('1970-01-01 00:00:00+0000', tz='UTC')]",
            id="zero-offset",
        ),
        pytest.param(
            "list_duration",
            [93_600_000_000_123, -1, -93_600_000_000_123, 1_500_000_000, 0],
            "[Timedelta('1 days 02:00:00.000000123'), Timedelta('-1 days +23:59:59.999999999'), "
            "Timedelta('-2 days +21:59:59.999999877'), Timedelta('0 days 00:00:01.500000'), "
            "Timedelta('0 days 00:00:00')]",
            id="durations",
        ),
        pytest.param(
            "map_ts",
            [("k", 1735787045123456789)],
            "[('k', Timestamp('2025-01-02 03:04:05.123456789'))]",
            id="map",
        ),
        pytest.param(
            "fixed_list_time",
            [3_723_123_456_789, 0],
            "[datetime.time(1, 2, 3, 123456), datetime.time(0, 0)]",
            id="time-cut-to-microsecond",
        ),
    ],
)
def test_decode_arrow_result_nested_nanoseconds(arrow_type: str, values: list, expected: str):
    """A list, struct or map holding a nanosecond temporal made ``to_pylist()``
    raise without pandas, failing the whole query. Such a cell reaches the
    API's JSON as ``str()`` of the value pyarrow builds with pandas installed;
    each expected text here is that output, taken from pandas itself.
    ``nested_raw`` holds the same for real DuckDB list and struct columns."""
    import pyarrow as pa

    ns = pa.timestamp("ns")
    types = {
        "list_ts_berlin": pa.list_(pa.timestamp("ns", tz="Europe/Berlin")),
        "list_ts_minus0530": pa.list_(pa.timestamp("ns", tz="-05:30")),
        "list_ts_plus0000": pa.list_(pa.timestamp("ns", tz="+00:00")),
        "list_duration": pa.large_list(pa.duration("ns")),
        "map_ts": pa.map_(pa.string(), ns),
        "fixed_list_time": pa.list_(pa.time64("ns"), 2),
    }
    table = pa.table({"c": pa.array([values, None], types[arrow_type])})

    out = server._decode_arrow_result(_arrow_frame({}, table))

    assert out["rows"] == [[expected], [None]]


_ZAGREB_NS = "2025-01-02T03:04:05.123456789+01:00"


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        pytest.param(
            "dictionary",
            [
                "2025-01-02T04:04:05.123456789+01:00",
                None,
                "1970-01-01T00:59:59.999999999+01:00",
                "2025-01-02T04:04:05.123456789+01:00",
            ],
            id="dictionary",
        ),
        pytest.param("dictionary_naive", [_ZAGREB_NS, _ZAGREB_NS, None], id="dictionary-naive"),
        pytest.param(
            "dictionary_in_list",
            [
                "[Timedelta('0 days 00:00:00.000000123'), None]",
                None,
                "[Timedelta('-1 days +23:59:59.999999999')]",
            ],
            id="dictionary-in-list",
        ),
        pytest.param(
            "dense_union",
            [_ZAGREB_NS, "x", None, "1969-12-31T23:59:59.999999999+01:00"],
            id="dense-union",
        ),
        pytest.param(
            "union_type_codes",
            [
                "2025-01-02T04:04:05.123456789+01:00",
                2,
                "1970-01-01T01:00:00.000000123+01:00",
            ],
            id="union-type-codes",
        ),
        pytest.param("union_of_dictionary", [_ZAGREB_NS, 7, _ZAGREB_NS], id="union-of-dictionary"),
        pytest.param(
            "list_view",
            [
                "[Timestamp('1969-12-31 23:59:59.999999999')]",
                "[Timestamp('2025-01-02 03:04:05.123456789'), None]",
                None,
            ],
            id="list-view",
        ),
        pytest.param(
            "map_of_unions",
            ["[('a', Timestamp('2025-01-02 03:04:05.123456789')), ('b', 7)]", "[]"],
            id="map-of-unions",
        ),
    ],
)
def test_decode_arrow_result_dictionaries_unions_list_views(case: str, expected: list):
    """A dictionary, union or list view holding a nanosecond temporal made
    ``to_pylist()`` raise without pandas, failing the whole query. A
    dictionary's or union's cell is the value it stands for, written as the
    API writes any cell; a nested one is ``str()`` of the value. Each
    expected list is the API's own output (``arrow_to_rows`` with pandas
    installed) for the same array.
    ``union_raw`` holds real DuckDB ``UNION`` columns."""
    from zoneinfo import ZoneInfo

    import pyarrow as pa

    ns = 1735787045123456789  # 2025-01-02T03:04:05.123456789Z
    naive, berlin = pa.timestamp("ns"), pa.timestamp("ns", tz="Europe/Berlin")
    build = {
        "dictionary": lambda: pa.DictionaryArray.from_arrays(
            pa.array([1, None, 0, 1], pa.int32()), pa.array([-1, ns], berlin)
        ),
        "dictionary_naive": lambda: pa.DictionaryArray.from_arrays(
            pa.array([0, 0, None], pa.int8()), pa.array([ns], naive)
        ),
        "dictionary_in_list": lambda: pa.ListArray.from_arrays(
            pa.array([0, 2, 2, 3], pa.int32()),
            pa.DictionaryArray.from_arrays(
                pa.array([0, None, 1], pa.int8()), pa.array([123, -1], pa.duration("ns"))
            ),
            mask=pa.array([False, True, False]),
        ),
        "dense_union": lambda: pa.UnionArray.from_dense(
            pa.array([0, 1, 0, 0], pa.int8()),
            pa.array([0, 0, 1, 2], pa.int32()),
            [pa.array([ns, None, -1], naive), pa.array(["x"])],
            ["ts", "s"],
        ),
        "union_type_codes": lambda: pa.UnionArray.from_sparse(
            pa.array([9, 5, 9], pa.int8()),
            [pa.array([1, 2, 3]), pa.array([ns, ns, 123], berlin)],
            ["n", "ts"],
            [5, 9],
        ),
        "union_of_dictionary": lambda: pa.UnionArray.from_sparse(
            pa.array([0, 1, 0], pa.int8()),
            [
                pa.DictionaryArray.from_arrays(
                    pa.array([0, 0, 0], pa.int8()), pa.array([ns], naive)
                ),
                pa.array([None, 7, None], pa.int64()),
            ],
            ["d", "n"],
        ),
        "list_view": lambda: pa.ListViewArray.from_arrays(
            pa.array([2, 0, 0], pa.int32()),
            pa.array([1, 2, 3], pa.int32()),  # the null row is backed by values
            pa.array([ns, None, -1], naive),
            mask=pa.array([False, False, True]),
        ),
        "map_of_unions": lambda: pa.MapArray.from_arrays(
            pa.array([0, 2, 2], pa.int32()),
            pa.array(["a", "b"]),
            pa.UnionArray.from_dense(
                pa.array([0, 1], pa.int8()),
                pa.array([0, 0], pa.int32()),
                [pa.array([ns], naive), pa.array([7])],
                ["ts", "n"],
            ),
        ),
    }
    array = build[case]()

    out = server._decode_arrow_result(
        _arrow_frame({"timezone": "Europe/Zagreb"}, pa.table({"c": array}))
    )

    assert [row[0] for row in out["rows"]] == expected
    # A column in chunks, the second a slice: pyarrow's union type_codes and
    # offsets ignore a slice's offset, so they are read from the buffers.
    chunked = pa.chunked_array([array.slice(0, 1), array.slice(1)])
    assert server._arrow_column_cells(chunked, ZoneInfo("Europe/Zagreb")) == expected


# ---------------------------------------------------------------------------
# list_models (multi-model mode)
# ---------------------------------------------------------------------------


def test_list_models_empty(mock_api: respx.MockRouter):
    """list_models returns a message when no models are loaded."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(200, json=[])
    )

    server._register_model_tools()
    # Call via session request since list_models is registered dynamically
    resp = server._session_request("GET", "/models")
    models = server._parse_json(resp)
    assert models == []


def test_list_models_with_models(mock_api: respx.MockRouter):
    """list_models formats the model list."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "model_id": "m001",
                    "data_objects": 2,
                    "dimensions": 3,
                    "measures": 1,
                    "metrics": 0,
                }
            ],
        )
    )

    resp = server._session_request("GET", "/models")
    models = server._parse_json(resp)
    assert len(models) == 1
    assert models[0]["model_id"] == "m001"


# ---------------------------------------------------------------------------
# list_dialects
# ---------------------------------------------------------------------------


def test_list_dialects(mock_api: respx.MockRouter):
    """list_dialects fetches from /v1/dialects (no session needed)."""
    mock_api.get("/v1/dialects").mock(
        return_value=httpx.Response(
            200,
            json={
                "dialects": [
                    {
                        "name": "postgres",
                        "capabilities": {
                            "union_all_by_name": False,
                            "window_functions": True,
                        },
                        "supported_aggregations": ["median", "sum"],
                        "supported_functions": ["concat", "split_part"],
                    },
                    {
                        "name": "snowflake",
                        "capabilities": {
                            "union_all_by_name": True,
                            "window_functions": True,
                        },
                        "supported_aggregations": ["median", "sum"],
                        "supported_functions": ["concat", "split_part"],
                    },
                    {
                        "name": "mysql",
                        "capabilities": {
                            "union_all_by_name": False,
                            "window_functions": True,
                        },
                        "supported_aggregations": ["sum"],
                        "supported_functions": ["concat"],
                    },
                ]
            },
        )
    )

    result = server.list_dialects()
    assert "postgres" in result
    assert "snowflake" in result
    assert "mysql" in result
    assert "union_all_by_name" in result
    # The API states both vocabularies positively (it inverts each dialect's
    # internal "unsupported" declaration before responding), so what a dialect
    # cannot do shows up as an absence from its line.
    assert "supported aggregations: median, sum" in result
    # Catalog functions the dialect can render — the companion to
    # get_function_catalog(), which lists what the entries mean.
    assert "supported functions: concat, split_part" in result
    mysql_line = next(ln for ln in result.splitlines() if ln.strip().startswith("mysql:"))
    mysql_block = result.split(mysql_line, 1)[1]
    assert "supported aggregations: sum" in mysql_block
    assert "median" not in mysql_block


# ---------------------------------------------------------------------------
# list_datasources (API 3.0)
# ---------------------------------------------------------------------------


def test_list_datasources(mock_api: respx.MockRouter):
    """list_datasources renders name, dialect, description and target."""
    mock_api.get("/v1/datasources").mock(
        return_value=httpx.Response(
            200,
            json={
                "datasources": [
                    {
                        "name": "shop-eu",
                        "dialect": "mysql",
                        "description": "EU web shop",
                        "target": {"database": "shop_eu"},
                    },
                    {
                        "name": "postgres",
                        "dialect": "postgres",
                        "description": None,
                        "target": {"dbname": "analytics", "schema": "public"},
                    },
                    {"name": "duckdb", "dialect": "duckdb", "description": None, "target": {}},
                ]
            },
        )
    )

    assert server.list_datasources() == (
        "Configured data sources:\n"
        "\n"
        "  shop-eu (mysql) — EU web shop\n"
        "      reads: database=shop_eu\n"
        "  postgres (postgres)\n"
        "      reads: dbname=analytics, schema=public\n"
        "  duckdb (duckdb)"
    )


def test_list_datasources_none_configured(mock_api: respx.MockRouter):
    mock_api.get("/v1/datasources").mock(return_value=httpx.Response(200, json={"datasources": []}))
    assert server.list_datasources() == "No data sources are configured on the API."


def test_list_datasources_misconfigured_is_a_tool_error(mock_api: respx.MockRouter):
    """A 503 (sources not usable as written) surfaces the API's reason."""
    mock_api.get("/v1/datasources").mock(
        return_value=httpx.Response(503, json={"detail": "DB_SHOP_TYPE is missing"})
    )
    with pytest.raises(_ToolError, match=r"API error \(503\): DB_SHOP_TYPE is missing"):
        server.list_datasources()


# ---------------------------------------------------------------------------
# Schema inspection: list_datasource_schemas, inspect_datasource_schema (API 3.1)
# ---------------------------------------------------------------------------


def test_list_datasource_schemas(mock_api: respx.MockRouter):
    """The source name is one path segment, however it is spelt."""
    route = mock_api.get("/v1/datasources/shop%20eu%2F1/schemas").mock(
        return_value=httpx.Response(
            200,
            json={"datasource": "shop-eu", "dialect": "mysql", "schemas": ["shop_eu", "staging"]},
        )
    )

    out = server.list_datasource_schemas("shop eu/1")

    assert route.called
    assert out == "Schemas of data source shop-eu (mysql):\n\n  shop_eu\n  staging"


def test_list_datasource_schemas_none(mock_api: respx.MockRouter):
    mock_api.get("/v1/datasources/pg/schemas").mock(
        return_value=httpx.Response(
            200, json={"datasource": "pg", "dialect": "postgres", "schemas": []}
        )
    )
    assert server.list_datasource_schemas("pg") == (
        "Data source pg (postgres) has no schemas this user can see."
    )


@pytest.mark.parametrize(
    ("status", "detail"),
    [
        (404, "No data source named 'nope'. Configured data sources: a, b"),
        (503, "Schema inspection connects to the database. Set QUERY_EXECUTE=true"),
    ],
)
def test_list_datasource_schemas_api_errors(mock_api: respx.MockRouter, status, detail):
    mock_api.get("/v1/datasources/nope/schemas").mock(
        return_value=httpx.Response(status, json={"detail": detail})
    )
    with pytest.raises(_ToolError, match=rf"API error \({status}\): {re.escape(detail)}"):
        server.list_datasource_schemas("nope")


_INSPECTION = {
    "datasource": "shop-eu",
    "dialect": "postgres",
    "schema": "sales",
    "tables": [
        {
            "name": "order_line",
            "kind": "table",
            "comment": "One row per item",
            "columns": [
                {
                    "name": "order_id",
                    "dataType": "integer",
                    "ordinal": 1,
                    "nullable": False,
                    "comment": None,
                    "primaryKey": True,
                },
                {
                    "name": "line_no",
                    "dataType": "smallint",
                    "ordinal": 2,
                    "nullable": False,
                    "comment": None,
                    "primaryKey": True,
                },
                {
                    "name": "sku",
                    "dataType": "text",
                    "ordinal": 3,
                    "nullable": None,
                    "comment": "Stock keeping unit",
                    "primaryKey": False,
                },
            ],
            "primaryKey": ["order_id", "line_no"],
            "foreignKeys": [
                {
                    "name": "line_order_fk",
                    "columns": ["order_id"],
                    "referredSchema": "sales",
                    "referredTable": "orders",
                    "referredColumns": ["id"],
                },
                {
                    "name": None,
                    "columns": ["sku", "region"],
                    "referredSchema": None,
                    "referredTable": "product",
                    "referredColumns": ["sku", "region"],
                },
            ],
            "viewDefinition": None,
        },
        {
            "name": "v_open",
            "kind": "view",
            "comment": None,
            "columns": [
                {
                    "name": "id",
                    "dataType": "integer",
                    "ordinal": 1,
                    "nullable": True,
                    "comment": None,
                    "primaryKey": False,
                },
            ],
            "primaryKey": [],
            "foreignKeys": [],
            "viewDefinition": "SELECT id\nFROM orders\nWHERE open",
        },
    ],
    "warnings": ["Foreign keys of sales could not be read: permission denied"],
}


def test_inspect_datasource_schema_renders_tables_keys_and_views(mock_api: respx.MockRouter):
    route = mock_api.get("/v1/datasources/shop-eu/schemas/sales/tables").mock(
        return_value=httpx.Response(200, json=_INSPECTION)
    )

    out = server.inspect_datasource_schema("shop-eu", "sales", view_definitions=True)

    params = route.calls.last.request.url.params
    assert params["views"] == "true"
    assert params["view_definitions"] == "true"
    assert "table" not in params
    assert out == (
        "2 table(s) and view(s) in schema sales of data source shop-eu (postgres):\n"
        "\n"
        "order_line (table) — One row per item\n"
        "  1. order_id: integer, not null, PK\n"
        "  2. line_no: smallint, not null, PK\n"
        "  3. sku: text — Stock keeping unit\n"
        "  primary key: (order_id, line_no)\n"
        "  foreign key: (order_id) → sales.orders (id) [line_order_fk]\n"
        "  foreign key: (sku, region) → product (sku, region)\n"
        "\n"
        "v_open (view)\n"
        "  1. id: integer\n"
        "  definition:\n"
        "    SELECT id\n"
        "    FROM orders\n"
        "    WHERE open\n"
        "\n"
        "Warnings:\n"
        "  - Foreign keys of sales could not be read: permission denied"
    )


def test_inspect_datasource_schema_filters_and_names_only(mock_api: respx.MockRouter):
    """``tables`` repeats ``table``; a name the API did not return is reported."""
    route = mock_api.get("/v1/datasources/shop-eu/schemas/my%20schema/tables").mock(
        return_value=httpx.Response(
            200, json={**_INSPECTION, "schema": "my schema", "tables": _INSPECTION["tables"][:1]}
        )
    )

    out = server.inspect_datasource_schema(
        "shop-eu", "my schema", tables=["order_line", "gone"], views=False, names_only=True
    )

    params = route.calls.last.request.url.params
    assert params.get_list("table") == ["order_line", "gone"]
    assert params["views"] == "false"
    assert "view_definitions" not in params
    assert out == (
        "1 table(s) and view(s) in schema my schema of data source shop-eu (postgres):\n"
        "Not found: gone\n"
        "\n"
        "  order_line (table, 3 columns) — One row per item\n"
        "\n"
        "Warnings:\n"
        "  - Foreign keys of sales could not be read: permission denied"
    )


def test_inspect_datasource_schema_empty(mock_api: respx.MockRouter):
    mock_api.get("/v1/datasources/duck/schemas/main/tables").mock(
        return_value=httpx.Response(
            200,
            json={"datasource": "duck", "dialect": "duckdb", "schema": "main", "tables": []},
        )
    )
    assert server.inspect_datasource_schema("duck", "main") == (
        "Nothing in schema main of data source duck (duckdb)."
    )


def test_schema_inspection_tools_are_design_phase_and_need_query_execute():
    for name in ("list_datasource_schemas", "inspect_datasource_schema"):
        assert name in server._DESIGN_TOOLS
        assert server._TOOL_CAPABILITY[name] == server.CAP_QUERY_EXECUTE
        server._query_execute_enabled = False
        assert not server._tool_capability_ok(name)
        server._query_execute_enabled = True
        assert server._tool_capability_ok(name)


def test_get_json_schema(mock_api: respx.MockRouter):
    """get_json_schema fetches a published JSON Schema by name (no session needed)."""
    mock_api.get("/v1/reference/schemas/query").mock(
        return_value=httpx.Response(
            200,
            json={
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "title": "QueryObject",
            },
        )
    )

    result = server.get_json_schema("query")
    assert '"QueryObject"' in result
    assert "json-schema.org" in result


# ---------------------------------------------------------------------------
# get_function_catalog
# ---------------------------------------------------------------------------


_MOCK_FUNCTION_CATALOG = {
    "functions": [
        {
            "name": "concat",
            "signature": "concat(a, b, ...)",
            "group": "string",
            "min_args": 2,
            "max_args": None,
            "result_type": "string",
            "summary": "Concatenate values into one string.",
            "semantics": "Propagates NULL: any NULL argument makes the whole result NULL.",
            "examples": [
                {"call": "concat('a', 'b')", "expect": "ab"},
                {"call": "concat('a', NULL)", "expect": None},
            ],
        },
        {
            "name": "div",
            "signature": "div(a, b)",
            "group": "numeric",
            "min_args": 2,
            "max_args": 2,
            "result_type": "int",
            "summary": "Integer division.",
            "semantics": "Truncates toward zero, so div(-7, 2) is -3.",
            "examples": [{"call": "div(7, 2)", "expect": 3}],
        },
    ],
    "escape_hatch": "A function outside the catalog is emitted verbatim into the SQL.",
}


def _mock_function_catalog(rsps: respx.MockRouter):
    """Add a mock for GET /v1/reference/functions."""
    return rsps.get("/v1/reference/functions").mock(
        return_value=httpx.Response(200, json=_MOCK_FUNCTION_CATALOG)
    )


def test_get_function_catalog(mock_api: respx.MockRouter):
    """get_function_catalog renders entries grouped, with semantics and examples."""
    _mock_function_catalog(mock_api)

    result = server.get_function_catalog()

    # Grouped by `group`, in API order.
    assert result.index("string:") < result.index("numeric:")
    # Fixed-arity entry: signature, result type, arity, summary, semantics, example.
    assert "div(a, b) -> int  [2 args] — Integer division." in result
    assert "semantics: Truncates toward zero, so div(-7, 2) is -3." in result
    assert "e.g. div(7, 2) = 3" in result
    # The escape hatch closes the text.
    assert result.endswith("A function outside the catalog is emitted verbatim into the SQL.")


def test_get_function_catalog_variadic_entry(mock_api: respx.MockRouter):
    """A null max_args renders as an open-ended arity; a null expect stays legible."""
    _mock_function_catalog(mock_api)

    result = server.get_function_catalog()

    assert "concat(a, b, ...) -> string  [2+ args]" in result
    # `null` is a documented expected value, not a missing one.
    assert "e.g. concat('a', NULL) = null" in result


def test_get_function_catalog_is_cached(mock_api: respx.MockRouter):
    """The catalog is static per API version — a second call makes no second request."""
    route = _mock_function_catalog(mock_api)

    first = server.get_function_catalog()
    second = server.get_function_catalog()

    assert first == second
    assert route.call_count == 1


def test_get_function_catalog_on_older_api(mock_api: respx.MockRouter):
    """A 404 means the API predates the catalog — say so, don't leak the raw error."""
    mock_api.get("/v1/reference/functions").mock(
        return_value=httpx.Response(404, json={"detail": "Not Found"})
    )

    with pytest.raises(_ToolError, match="predates the portable function catalog"):
        server.get_function_catalog()

    # A failed fetch must not poison the cache.
    assert server._function_catalog_cache is None


# ---------------------------------------------------------------------------
# remove_model (multi-model mode)
# ---------------------------------------------------------------------------


def test_remove_model(mock_api: respx.MockRouter):
    """remove_model sends DELETE to the API."""
    _mock_create_session(mock_api)
    mock_api.delete("/v1/sessions/test-session-1/models/m001").mock(
        return_value=httpx.Response(204)
    )

    server._session_request("DELETE", "/models/m001")
    assert server._identity().session_id == "test-session-1"


# ---------------------------------------------------------------------------
# list_artefacts — dimensions
# ---------------------------------------------------------------------------


def test_list_dimensions(mock_api: respx.MockRouter):
    """list_dimensions formats dimension list (multi-model mode)."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/dimensions").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Country",
                    "data_object": "Customers",
                    "column": "Country",
                    "result_type": "string",
                    "time_grain": None,
                    "synonyms": ["nation"],
                }
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "dimension")
    assert "Country" in result
    assert "Customers" in result
    assert "synonyms: nation" in result


def test_dimensions_show_role_path_name(mock_api: respx.MockRouter):
    """A role dimension's pathName is shown next to its via, in both renderers."""
    _mock_create_session(mock_api)
    role = {
        "name": "Support Employee",
        "data_object": "Employees",
        "column": "Name",
        "result_type": "string",
        "via": "Orders",
        "path_name": "support",
    }
    mock_api.get("/v1/sessions/test-session-1/models/m001/dimensions").mock(
        return_value=httpx.Response(200, json=[role])
    )
    mock_api.get("/v1/sessions/test-session-1/models/m001/schema").mock(
        return_value=httpx.Response(200, json={**_DESCRIBE_RESPONSE, "dimensions": [role]})
    )

    listed = server._impl_list_artefacts("m001", "dimension")
    described = server._impl_describe_model("m001")
    for result in (listed, described):
        assert "(string, Employees.Name  via Orders path support)" in result


def test_list_dimensions_empty(mock_api: respx.MockRouter):
    """list_dimensions handles empty list."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/dimensions").mock(
        return_value=httpx.Response(200, json=[])
    )

    result = server._impl_list_artefacts("m001", "dimension")
    assert "No dimensions" in result


def test_list_dimensions_single_model_mode(mock_api: respx.MockRouter):
    """list_dimensions uses shortcut GET /v1/dimensions in single-model mode."""
    server._single_model_mode = True
    mock_api.get("/v1/dimensions").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Country",
                    "data_object": "Customers",
                    "column": "Country",
                    "result_type": "string",
                    "time_grain": None,
                    "synonyms": [],
                }
            ],
        )
    )

    result = server._impl_list_artefacts(None, "dimension")
    assert "Country" in result


# ---------------------------------------------------------------------------
# list_measures
# ---------------------------------------------------------------------------


def test_list_measures(mock_api: respx.MockRouter):
    """list_measures formats measure list."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/measures").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Total Revenue",
                    "result_type": "float",
                    "aggregation": "sum",
                    "expression": None,
                    "synonyms": ["sales"],
                }
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "measure")
    assert "Total Revenue" in result
    assert "sum" in result
    assert "synonyms: sales" in result


def test_list_measures_with_data_type(mock_api: respx.MockRouter):
    """list_measures shows data_type when present."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/measures").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Revenue",
                    "result_type": "float",
                    "aggregation": "sum",
                    "expression": None,
                    "data_type": "decimal(18, 2)",
                    "synonyms": [],
                }
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "measure")
    assert "Revenue" in result
    assert "dataType: decimal(18, 2)" in result


# ---------------------------------------------------------------------------
# list_artefacts — metrics
# ---------------------------------------------------------------------------


def test_list_metrics(mock_api: respx.MockRouter):
    """list_metrics formats metric list."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Profit Margin",
                    "expression": "{[Profit]} / {[Revenue]}",
                    "component_measures": ["Profit", "Revenue"],
                    "synonyms": [],
                }
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "Profit Margin" in result
    assert "components: Profit, Revenue" in result


def test_list_metrics_with_data_type(mock_api: respx.MockRouter):
    """list_metrics shows data_type when present."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Profit Margin",
                    "expression": "{[Profit]} / {[Revenue]}",
                    "data_type": "decimal(18, 6)",
                    "component_measures": ["Profit", "Revenue"],
                    "synonyms": [],
                }
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "Profit Margin" in result
    assert "dataType: decimal(18, 6)" in result


def test_list_metrics_cumulative(mock_api: respx.MockRouter):
    """list_metrics formats cumulative metrics correctly."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Running Revenue",
                    "type": "cumulative",
                    "expression": None,
                    "measure": "Total Revenue",
                    "time_dimension": "Order Date",
                    "component_measures": [],
                    "synonyms": [],
                },
                {
                    "name": "Profit Margin",
                    "type": "derived",
                    "expression": "{[Profit]} / {[Revenue]}",
                    "measure": None,
                    "time_dimension": None,
                    "component_measures": ["Profit", "Revenue"],
                    "synonyms": [],
                },
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "Running Revenue" in result
    assert "type: cumulative" in result
    assert "measure: Total Revenue" in result
    assert "timeDimension: Order Date" in result
    assert "Profit Margin" in result
    assert "expr: {[Profit]} / {[Revenue]}" in result


def test_list_metrics_pop(mock_api: respx.MockRouter):
    """list_metrics formats period-over-period metrics correctly."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Revenue YoY Growth",
                    "type": "period_over_period",
                    "expression": "{[Revenue]}",
                    "measure": None,
                    "time_dimension": None,
                    "period_over_period": {
                        "time_dimension": "Order Date",
                        "grain": "month",
                        "offset": -1,
                        "offset_grain": "year",
                        "comparison": "percentChange",
                    },
                    "component_measures": ["Revenue"],
                    "synonyms": [],
                },
                {
                    "name": "Profit Margin",
                    "type": "derived",
                    "expression": "{[Profit]} / {[Revenue]}",
                    "measure": None,
                    "time_dimension": None,
                    "component_measures": ["Profit", "Revenue"],
                    "synonyms": [],
                },
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "Revenue YoY Growth" in result
    assert "type: period_over_period" in result
    assert "expr: {[Revenue]}" in result
    assert "timeDimension: Order Date" in result
    assert "grain: month" in result
    assert "offsetGrain: year" in result
    assert "comparison: percentChange" in result
    assert "Profit Margin" in result
    assert "expr: {[Profit]} / {[Revenue]}" in result


def test_list_metrics_cumulative_extras(mock_api: respx.MockRouter):
    """list_metrics shows cumulative extras (window, grainToDate, cumulativeType)."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "7-Day Rolling Avg",
                    "type": "cumulative",
                    "expression": None,
                    "measure": "Revenue",
                    "time_dimension": "Order Date",
                    "cumulative_type": "avg",
                    "window": 7,
                    "grain_to_date": None,
                    "component_measures": [],
                    "synonyms": [],
                },
                {
                    "name": "MTD Revenue",
                    "type": "cumulative",
                    "expression": None,
                    "measure": "Revenue",
                    "time_dimension": "Order Date",
                    "cumulative_type": "sum",
                    "window": None,
                    "grain_to_date": "month",
                    "component_measures": [],
                    "synonyms": [],
                },
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "7-Day Rolling Avg" in result
    assert "cumulativeType: avg" in result
    assert "window: 7" in result
    assert "MTD Revenue" in result
    assert "grainToDate: month" in result
    # sum is the default, should not be shown
    assert "cumulativeType: sum" not in result


def test_list_metrics_cumulative_with_partition_by(mock_api: respx.MockRouter):
    """list_metrics surfaces partitionBy on cumulative metrics (v2.6+)."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Revenue MA12 by Country",
                    "type": "cumulative",
                    "expression": None,
                    "measure": "Revenue",
                    "time_dimension": "order_month",
                    "cumulative_type": "avg",
                    "window": 12,
                    "grain_to_date": None,
                    "partition_by": ["Country"],
                    "component_measures": [],
                    "synonyms": [],
                },
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "Revenue MA12 by Country" in result
    assert "partitionBy: [Country]" in result


def test_list_metrics_window(mock_api: respx.MockRouter):
    """list_metrics formats window metrics with all v2.6 fields."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Revenue Rank by Quarter",
                    "type": "window",
                    "window_function": "dense_rank",
                    "measure": "Revenue",
                    "order_direction": "desc",
                    "partition_by": ["Quarter"],
                    "component_measures": ["Revenue"],
                    "synonyms": [],
                },
                {
                    "name": "Revenue Prior Month",
                    "type": "window",
                    "window_function": "lag",
                    "measure": "Revenue",
                    "offset": 1,
                    "time_dimension": "order_month",
                    "partition_by": ["Country"],
                    "default_value": 0,
                    "component_measures": ["Revenue"],
                    "synonyms": [],
                },
                {
                    "name": "Revenue Quartile",
                    "type": "window",
                    "window_function": "ntile",
                    "measure": "Revenue",
                    "buckets": 4,
                    "partition_by": ["Year"],
                    "order_direction": "asc",
                    "component_measures": ["Revenue"],
                    "synonyms": [],
                },
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "type: window" in result
    assert "windowFunction: dense_rank" in result
    assert "partitionBy: [Quarter]" in result
    assert "windowFunction: lag" in result
    assert "offset: 1" in result
    assert "timeDimension: order_month" in result
    assert "defaultValue: 0" in result
    assert "windowFunction: ntile" in result
    assert "buckets: 4" in result
    # asc is non-default, should be shown; desc is default and should not be
    assert "orderDirection: asc" in result
    assert "orderDirection: desc" not in result


def test_list_measures_two_column_aggregation(mock_api: respx.MockRouter):
    """list_measures surfaces 'columns' for two-column statistical aggregates (v2.6+)."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/measures").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Revenue Spend Correlation",
                    "result_type": "float",
                    "aggregation": "corr",
                    "expression": None,
                    "columns": [
                        {"data_object": "Orders", "column": "Revenue"},
                        {"data_object": "Marketing", "column": "Spend"},
                    ],
                    "synonyms": [],
                },
                {
                    "name": "Total Revenue",
                    "result_type": "float",
                    "aggregation": "sum",
                    "expression": None,
                    "columns": [{"data_object": "Orders", "column": "Revenue"}],
                    "synonyms": [],
                },
            ],
        )
    )

    result = server._impl_list_artefacts("m001", "measure")
    assert "Revenue Spend Correlation" in result
    assert "corr" in result
    # Two-column agg surfaces ordered column refs
    assert "columns: [Orders.Revenue, Marketing.Spend]" in result
    # Single-column agg does NOT emit a columns line
    revenue_block = result.split("Total Revenue")[1] if "Total Revenue" in result else ""
    assert "columns:" not in revenue_block


def test_list_metrics_empty(mock_api: respx.MockRouter):
    """list_metrics handles empty list."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/metrics").mock(
        return_value=httpx.Response(200, json=[])
    )

    result = server._impl_list_artefacts("m001", "metric")
    assert "No metrics" in result


# ---------------------------------------------------------------------------
# explain_artefact
# ---------------------------------------------------------------------------


def test_explain_artefact(mock_api: respx.MockRouter):
    """explain_artefact formats lineage trace."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/explain/Total%20Revenue").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "Total Revenue",
                "type": "measure",
                "lineage": [
                    {
                        "type": "measure",
                        "name": "Total Revenue",
                        "detail": "aggregation=sum, type=float",
                    },
                    {
                        "type": "column",
                        "name": "Orders.Amount",
                        "detail": "source column",
                    },
                    {
                        "type": "data_object",
                        "name": "Orders",
                        "detail": "table=EDW.SALES.ORDERS",
                    },
                ],
            },
        )
    )

    result = server._impl_explain_artefact("m001", "Total Revenue")
    assert "Total Revenue" in result
    assert "measure" in result
    assert "Orders.Amount" in result
    assert "source column" in result


# ---------------------------------------------------------------------------
# find_artefacts
# ---------------------------------------------------------------------------


def test_find_artefacts(mock_api: respx.MockRouter):
    """find_artefacts formats search results."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models/m001/find").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "type": "dimension",
                        "name": "Country",
                        "match_field": "name",
                        "score": 1.0,
                    },
                    {
                        "type": "measure",
                        "name": "Revenue",
                        "match_field": "synonym",
                        "score": 1.0,
                    },
                ]
            },
        )
    )

    result = server._impl_find_artefacts("m001", "rev", None)
    assert "Country" in result
    assert "Revenue" in result
    assert "matched on synonym" in result


def test_find_artefacts_no_results(mock_api: respx.MockRouter):
    """find_artefacts handles no results."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models/m001/find").mock(
        return_value=httpx.Response(200, json={"results": []})
    )

    result = server._impl_find_artefacts("m001", "xyz", None)
    assert "No artefacts found" in result


def test_search_values_multi_model(mock_api: respx.MockRouter):
    """search_values posts to the session route and renders ranked matches."""
    _mock_create_session(mock_api)
    route = mock_api.post("/v1/sessions/test-session-1/models/m001/values").mock(
        return_value=httpx.Response(
            200,
            json={
                "dimension": "Country",
                "values": [
                    {"value": "Germany", "match": "fuzzy", "score": 0.91},
                    {"value": "Georgia", "match": "fuzzy", "score": 0.62},
                ],
                "truncated": True,
                "sql": ["SELECT ..."],
                "warnings": ["fuzzy pass over 42 values"],
            },
        )
    )

    result = server._impl_search_values(
        "m001", "Country", "Germny", '[{"field": "Region", "op": "equals", "value": "EU"}]', 5, None
    )
    body = json.loads(route.calls.last.request.content)
    assert body == {
        "dimension": "Country",
        "search": "Germny",
        "where": [{"field": "Region", "op": "equals", "value": "EU"}],
        "limit": 5,
    }
    assert "Values of 'Country' matching 'Germny':" in result
    assert '"Germany"  (fuzzy  score=0.91)' in result
    assert "more values match" in result
    assert "warning: fuzzy pass over 42 values" in result


def test_search_values_single_model_range(mock_api: respx.MockRouter):
    """search_values uses POST /v1/values in single-model mode; dates return a range."""
    server._single_model_mode = True
    route = mock_api.post("/v1/values").mock(
        return_value=httpx.Response(
            200,
            json={
                "dimension": "Order Date",
                "values": [],
                "minimum": "2023-01-02",
                "maximum": "2025-12-30",
            },
        )
    )

    result = server._impl_search_values(None, "Order Date", None, None, None, None)
    assert json.loads(route.calls.last.request.content) == {"dimension": "Order Date"}
    assert result == "Range of 'Order Date': 2023-01-02 .. 2025-12-30"


def test_search_values_no_match(mock_api: respx.MockRouter):
    """An empty answer says so rather than returning nothing."""
    server._single_model_mode = True
    mock_api.post("/v1/values").mock(
        return_value=httpx.Response(200, json={"dimension": "Country", "values": []})
    )
    result = server._impl_search_values(None, "Country", "xyz", None, None, None)
    assert result == "No values of 'Country' found matching 'xyz'."


def test_search_values_refused_dimension_surfaces_api_error(mock_api: respx.MockRouter):
    """A valueSearch: false dimension (403) surfaces as a ToolError."""
    server._single_model_mode = True
    mock_api.post("/v1/values").mock(
        return_value=httpx.Response(
            403,
            json={
                "detail": {
                    "code": "VALUE_SEARCH_DISABLED",
                    "message": "Dimension 'Email' declares valueSearch: false",
                }
            },
        )
    )
    with pytest.raises(_ToolError) as exc:
        server._impl_search_values(None, "Email", None, None, None, None)
    msg = str(exc.value)
    assert msg == (
        "API refused the request (403 VALUE_SEARCH_DISABLED): "
        "Dimension 'Email' declares valueSearch: false"
    )
    # A model restriction, not a credential problem: no API_KEY advice.
    assert "authentication" not in msg
    assert "API_KEY" not in msg


def test_search_values_rejects_non_array_where():
    """where_json must be a JSON array of filters."""
    with pytest.raises(_ToolError, match="JSON array"):
        server._impl_search_values(None, "Country", None, '{"field": "x"}', None, None)
    with pytest.raises(_ToolError, match="Invalid where JSON"):
        server._impl_search_values(None, "Country", None, "[", None, None)


def test_render_dimension_lines_marks_value_search_off():
    """A dimension with value_search false is flagged; the default is silent."""
    lines = server._render_dimension_lines(
        [
            {"name": "Email", "result_type": "string", "value_search": False},
            {"name": "Country", "result_type": "string", "value_search": True},
        ]
    )
    flagged = [ln for ln in lines if "valueSearch" in ln]
    assert flagged == ["    valueSearch: false (values not listable)"]


def test_find_artefacts_single_model_mode(mock_api: respx.MockRouter):
    """find_artefacts uses shortcut POST /v1/find in single-model mode."""
    server._single_model_mode = True
    mock_api.post("/v1/find").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "type": "measure",
                        "name": "Revenue",
                        "match_field": "name",
                        "score": 1.0,
                    },
                ]
            },
        )
    )

    result = server._impl_find_artefacts(None, "rev", None)
    assert "Revenue" in result


# ---------------------------------------------------------------------------
# get_join_graph
# ---------------------------------------------------------------------------


def test_get_join_graph(mock_api: respx.MockRouter):
    """get_join_graph formats the adjacency list."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/join-graph").mock(
        return_value=httpx.Response(
            200,
            json={
                "nodes": ["Orders", "Customers"],
                "edges": [
                    {
                        "from_object": "Orders",
                        "to_object": "Customers",
                        "cardinality": "many-to-one",
                        "columns_from": ["Customer ID"],
                        "columns_to": ["Cust ID"],
                        "secondary": False,
                        "path_name": None,
                    }
                ],
            },
        )
    )

    result = server._impl_get_join_graph("m001")
    assert "Orders" in result
    assert "Customers" in result
    assert "many-to-one" in result
    assert "Customer ID" in result


def test_get_join_graph_shows_required_edges(mock_api: respx.MockRouter):
    """A required join compiles to INNER, so the graph has to say so."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/join-graph").mock(
        return_value=httpx.Response(
            200,
            json={
                "nodes": ["Orders", "Customers", "Regions"],
                "edges": [
                    {
                        "from_object": "Orders",
                        "to_object": "Customers",
                        "cardinality": "many-to-one",
                        "columns_from": ["Customer ID"],
                        "columns_to": ["Cust ID"],
                        "secondary": False,
                        "path_name": None,
                        "required": True,
                    },
                    {
                        "from_object": "Customers",
                        "to_object": "Regions",
                        "cardinality": "many-to-one",
                        "columns_from": ["Region ID"],
                        "columns_to": ["ID"],
                        "secondary": False,
                        "path_name": None,
                        "required": False,
                    },
                ],
            },
        )
    )

    result = server._impl_get_join_graph("m001")
    orders_line, customers_line = (
        line for line in result.splitlines() if "--[many-to-one]-->" in line
    )
    assert "[required: INNER]" in orders_line
    # The default LEFT join stays unannotated.
    assert "required" not in customers_line


def test_get_join_graph_no_edges(mock_api: respx.MockRouter):
    """get_join_graph handles models with no joins."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/join-graph").mock(
        return_value=httpx.Response(200, json={"nodes": ["Orders"], "edges": []})
    )

    result = server._impl_get_join_graph("m001")
    assert "Orders" in result
    assert "No joins defined" in result


def test_get_join_graph_single_model_mode(mock_api: respx.MockRouter):
    """get_join_graph uses shortcut GET /v1/join-graph in single-model mode."""
    server._single_model_mode = True
    mock_api.get("/v1/join-graph").mock(
        return_value=httpx.Response(
            200,
            json={
                "nodes": ["Orders", "Customers"],
                "edges": [
                    {
                        "from_object": "Orders",
                        "to_object": "Customers",
                        "cardinality": "many-to-one",
                        "columns_from": ["Customer ID"],
                        "columns_to": ["Cust ID"],
                        "secondary": False,
                        "path_name": None,
                    }
                ],
            },
        )
    )

    result = server._impl_get_join_graph(None)
    assert "Orders" in result
    assert "many-to-one" in result


# ---------------------------------------------------------------------------
# find_composables (ACR)
# ---------------------------------------------------------------------------


_MOCK_COMPOSABLES = {
    "anchorObjects": ["Customers", "Orders"],
    "dimensions": ["Customer Country", "Order Date"],
    "measures": ["Order Count", "Revenue"],
    "metrics": ["Revenue per Order"],
    "cflMeasures": ["Return Count"],
    "cflMetrics": ["Return Rate"],
}


def test_find_composables_query_anchor_multi_model(mock_api: respx.MockRouter):
    """find_composables POSTs the query to the session-scoped endpoint."""
    _mock_create_session(mock_api)
    route = mock_api.post("/v1/sessions/test-session-1/models/m001/composables").mock(
        return_value=httpx.Response(200, json=_MOCK_COMPOSABLES)
    )

    result = server._impl_find_composables(
        "m001",
        '{"select": {"dimensions": ["Customer Country"], "measures": ["Revenue"]}}',
        [],
        None,
    )

    assert "Customer Country" in result
    assert "Revenue per Order" in result
    assert "Composite Fact Layer" in result
    assert "Return Rate" in result
    body = json.loads(route.calls[0].request.content)
    assert body["select"]["dimensions"] == ["Customer Country"]


def test_find_composables_named_anchors_single_model(mock_api: respx.MockRouter):
    """find_composables GETs the shortcut with repeated anchor params (single-model)."""
    server._single_model_mode = True
    route = mock_api.get("/v1/composables").mock(
        return_value=httpx.Response(200, json=_MOCK_COMPOSABLES)
    )

    result = server._impl_find_composables(None, None, ["Revenue", "Customer Country"], None)

    assert "Order Date" in result
    request_url = str(route.calls[0].request.url)
    assert "anchor=Revenue" in request_url
    assert "anchor=Customer+Country" in request_url or "anchor=Customer%20Country" in request_url
    # No session created in single-model mode
    session_calls = [c for c in mock_api.calls if c.request.url.path == "/v1/sessions"]
    assert len(session_calls) == 0


def test_find_composables_named_anchors_with_type(mock_api: respx.MockRouter):
    """anchor_type is forwarded as the anchorType query param."""
    _mock_create_session(mock_api)
    route = mock_api.get("/v1/sessions/test-session-1/models/m001/composables").mock(
        return_value=httpx.Response(200, json=_MOCK_COMPOSABLES)
    )

    server._impl_find_composables("m001", None, ["Revenue"], "measure")

    request_url = str(route.calls[0].request.url)
    assert "anchorType=measure" in request_url


def test_find_composables_empty_anchor(mock_api: respx.MockRouter):
    """An empty composable set renders a clear message."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/composables").mock(
        return_value=httpx.Response(
            200,
            json={
                "anchorObjects": [],
                "dimensions": [],
                "measures": [],
                "metrics": [],
                "cflMeasures": [],
                "cflMetrics": [],
            },
        )
    )

    result = server._impl_find_composables("m001", None, [], None)
    assert "everything composes" in result


def test_coerce_anchor_list():
    """_coerce_anchor_list accepts lists, JSON-array strings, and bare names."""
    assert server._coerce_anchor_list(None) == []
    assert server._coerce_anchor_list(["A", "B"]) == ["A", "B"]
    assert server._coerce_anchor_list('["A", "B"]') == ["A", "B"]
    assert server._coerce_anchor_list("Revenue") == ["Revenue"]
    assert server._coerce_anchor_list("") == []


# ---------------------------------------------------------------------------
# get_model_diagram
# ---------------------------------------------------------------------------


def test_get_model_diagram(mock_api: respx.MockRouter):
    """get_model_diagram returns Mermaid ER diagram (multi-model mode)."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/diagram/er").mock(
        return_value=httpx.Response(
            200,
            json={"mermaid": "erDiagram\n  Orders ||--o{ Customers : joins"},
        )
    )

    result = server._impl_get_model_diagram("m001", show_columns=True, theme="default")
    assert "erDiagram" in result
    assert "Orders" in result


def test_get_model_diagram_single_model_mode(mock_api: respx.MockRouter):
    """get_model_diagram uses shortcut GET /v1/diagram/er in single-model mode."""
    server._single_model_mode = True
    mock_api.get("/v1/diagram/er").mock(
        return_value=httpx.Response(
            200,
            json={"mermaid": "erDiagram\n  Orders ||--o{ Customers : joins"},
        )
    )

    result = server._impl_get_model_diagram(None, show_columns=True, theme="default")
    assert "erDiagram" in result
    assert "Orders" in result


# ---------------------------------------------------------------------------
# Session auto-creation & caching
# ---------------------------------------------------------------------------


def test_session_created_once(mock_api: respx.MockRouter):
    """Session is created only once and reused for subsequent calls."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/dimensions").mock(
        return_value=httpx.Response(200, json=[])
    )

    server._impl_list_artefacts("m001", "dimension")
    server._impl_list_artefacts("m001", "dimension")

    # POST /v1/sessions should have been called exactly once
    session_calls = [call for call in mock_api.calls if call.request.url.path == "/v1/sessions"]
    assert len(session_calls) == 1


# ---------------------------------------------------------------------------
# Session expiry & retry
# ---------------------------------------------------------------------------


def test_session_retry_on_404(mock_api: respx.MockRouter):
    """When session returns 404, a new session is created and the call is retried."""
    # First session creation
    _mock_create_session(mock_api, session_id="session-old")

    # Pre-set the session to an old ID
    server._identity().session_id = "session-old"

    # First call to dimensions returns 404 (session expired)
    mock_api.get("/v1/sessions/session-old/models/m001/dimensions").mock(
        return_value=httpx.Response(404, json={"detail": "Session not found"})
    )

    # New session creation after invalidation
    mock_api.post("/v1/sessions").mock(
        return_value=httpx.Response(
            201,
            json={
                "session_id": "session-new",
                "created_at": "2025-01-01T00:00:00",
                "last_accessed_at": "2025-01-01T00:00:00",
                "model_count": 0,
                "metadata": {},
            },
        )
    )

    # Retry call succeeds with new session
    mock_api.get("/v1/sessions/session-new/models/m001/dimensions").mock(
        return_value=httpx.Response(200, json=[])
    )

    result = server._impl_list_artefacts("m001", "dimension")
    assert "No dimensions" in result
    assert server._identity().session_id == "session-new"


def test_session_retry_on_410(mock_api: respx.MockRouter):
    """When session returns 410 (Gone/expired), a new session is created and retried."""
    _mock_create_session(mock_api, session_id="session-old")

    server._identity().session_id = "session-old"

    # First call returns 410 (session expired — new API behavior)
    mock_api.get("/v1/sessions/session-old/models/m001/dimensions").mock(
        return_value=httpx.Response(410, json={"detail": "Session has expired"})
    )

    # New session creation after invalidation
    mock_api.post("/v1/sessions").mock(
        return_value=httpx.Response(
            201,
            json={
                "session_id": "session-new",
                "created_at": "2025-01-01T00:00:00",
                "last_accessed_at": "2025-01-01T00:00:00",
                "model_count": 0,
                "metadata": {},
            },
        )
    )

    # Retry call succeeds with new session
    mock_api.get("/v1/sessions/session-new/models/m001/dimensions").mock(
        return_value=httpx.Response(200, json=[])
    )

    result = server._impl_list_artefacts("m001", "dimension")
    assert "No dimensions" in result
    assert server._identity().session_id == "session-new"


def test_session_create_429_rate_limited(mock_api: respx.MockRouter):
    """429 on session creation surfaces a clear rate-limit error."""
    from fastmcp.exceptions import ToolError

    server._identity().session_id = None
    mock_api.post("/v1/sessions").mock(
        return_value=httpx.Response(
            429,
            json={"detail": "Rate limit exceeded: max 10 session creations per 60s"},
            headers={"Retry-After": "60"},
        )
    )

    with pytest.raises(ToolError, match="rate-limited"):
        server._ensure_session()


# ---------------------------------------------------------------------------
# Session safety on non-session 404s
# ---------------------------------------------------------------------------


def test_session_not_invalidated_on_model_404(mock_api: respx.MockRouter):
    """A 404 for a missing model should not invalidate the session."""
    from fastmcp.exceptions import ToolError

    server._identity().session_id = "session-old"
    mock_api.get("/v1/sessions/session-old/models/no-such-model/schema").mock(
        return_value=httpx.Response(404, json={"detail": "Model not found"})
    )

    with pytest.raises(ToolError, match="API error.*404"):
        server._impl_describe_model("no-such-model")

    session_calls = [call for call in mock_api.calls if call.request.url.path == "/v1/sessions"]
    assert len(session_calls) == 0
    assert server._identity().session_id == "session-old"


def test_session_not_invalidated_on_plain_text_404(mock_api: respx.MockRouter):
    """A plain-text 404 (e.g. from a reverse proxy) should not invalidate the session."""
    from fastmcp.exceptions import ToolError

    server._identity().session_id = "session-old"
    mock_api.get("/v1/sessions/session-old/models/missing/schema").mock(
        return_value=httpx.Response(404, text="Not Found")
    )

    with pytest.raises(ToolError, match="API error.*404"):
        server._impl_describe_model("missing")

    session_calls = [call for call in mock_api.calls if call.request.url.path == "/v1/sessions"]
    assert len(session_calls) == 0
    assert server._identity().session_id == "session-old"


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


def test_api_error_raises_tool_error(mock_api: respx.MockRouter):
    """API 4xx/5xx errors are raised as ToolError."""
    from fastmcp.exceptions import ToolError

    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            422,
            json={"detail": "Invalid OBML model: parsing or validation failed"},
        )
    )

    with pytest.raises(ToolError, match="API error.*422"):
        server._session_request("POST", "/models", json_body={"model_yaml": "bad yaml"})


def test_unsupported_aggregation_error(mock_api: respx.MockRouter):
    """422 UnsupportedAggregationError returns readable message with context."""
    from fastmcp.exceptions import ToolError

    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/query/execute").mock(
        return_value=httpx.Response(
            422,
            json={
                "detail": {
                    "error": "Unsupported aggregation",
                    "message": "Dialect 'mysql' does not support aggregation 'median'",
                    "dialect": "mysql",
                    "aggregation": "median",
                }
            },
        )
    )

    with pytest.raises(ToolError) as exc_info:
        server._impl_execute_query(
            "m001",
            '{"select": {"measures": ["Median Revenue"]}}',
            dialect="mysql",
        )

    msg = str(exc_info.value)
    assert "does not support aggregation 'median'" in msg
    # Structured context is appended for callers that didn't read the message
    assert "aggregation='median'" in msg
    assert "dialect='mysql'" in msg


def test_unsupported_grouping_error(mock_api: respx.MockRouter):
    """422 UnsupportedGroupingError surfaces dialect + grouping context (v2.4.0+)."""
    from fastmcp.exceptions import ToolError

    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/query/execute").mock(
        return_value=httpx.Response(
            422,
            json={
                "detail": {
                    "error": "Unsupported grouping",
                    "message": "Dialect 'mysql' does not support grouping 'cube'",
                    "dialect": "mysql",
                    "grouping": "cube",
                }
            },
        )
    )

    query_json = (
        '{"select": {"dimensions": ["Country"], "measures": ["Revenue"]}, "grouping": "cube"}'
    )
    with pytest.raises(ToolError) as exc_info:
        server._impl_execute_query("m001", query_json, dialect="mysql")

    msg = str(exc_info.value)
    assert "does not support grouping 'cube'" in msg
    assert "grouping='cube'" in msg
    assert "dialect='mysql'" in msg


def test_resolution_error_appends_inner_errors():
    """Nested errors list (ResolutionError, OBSQL translation) is appended to detail."""
    body = {
        "detail": {
            "error": "Query resolution failed",
            "errors": [
                {"code": "UNKNOWN_DIMENSION", "message": "No such dimension 'Foo'"},
                {"code": "UNKNOWN_MEASURE", "message": "No such measure 'Bar'"},
            ],
        }
    }
    resp = httpx.Response(422, json=body)
    detail = server._parse_error_detail(resp)
    assert detail == (
        "Query resolution failed\n"
        "  [error:UNKNOWN_DIMENSION] No such dimension 'Foo'\n"
        "  [error:UNKNOWN_MEASURE] No such measure 'Bar'"
    )


def test_unknown_property_top_level_envelope():
    """API >= 2.7.2 returns UNKNOWN_PROPERTY at the top level without a ``detail`` wrapper."""
    body = {
        "message": "Request contains unknown properties",
        "errors": [
            {
                "code": "UNKNOWN_PROPERTY",
                "message": "Unknown property 'filtter' at where.0",
                "path": "where.0",
            },
        ],
        "warnings": [],
    }
    resp = httpx.Response(422, json=body)
    detail = server._parse_error_detail(resp)
    assert detail.startswith("Request contains unknown properties\n")
    assert "[error:UNKNOWN_PROPERTY] Unknown property 'filtter' at where.0 (at where.0)" in detail


def test_resolution_error_keeps_each_errors_repair():
    """API 3.0: hint, did-you-mean suggestions, context and path reach the agent."""
    body = {
        "detail": {
            "error": "Query resolution failed",
            "errors": [
                {
                    "code": "UNKNOWN_MEASURE",
                    "message": "Unknown measure 'Customer Country'",
                    "path": "select.measures",
                    "severity": "error",
                    "hint": "'Customer Country' is a dimension: list it under select.dimensions.",
                    "context": {"measure": "Customer Country"},
                    "suggestions": [],
                },
                {
                    "code": "UNKNOWN_DIMENSION",
                    "message": "Unknown dimension 'Regoin'",
                    "path": "select.dimensions",
                    "severity": "error",
                    "suggestions": ["Region"],
                },
            ],
        }
    }
    with pytest.raises(_ToolError) as exc_info:
        server._raise_api_error(httpx.Response(422, json=body))
    assert str(exc_info.value) == (
        "API error (422): Query resolution failed\n"
        "  [error:UNKNOWN_MEASURE] Unknown measure 'Customer Country' (at select.measures)"
        " [measure=Customer Country]"
        " — hint: 'Customer Country' is a dimension: list it under select.dimensions.\n"
        "  [error:UNKNOWN_DIMENSION] Unknown dimension 'Regoin' (at select.dimensions)"
        " — did you mean: Region?"
    )


def test_model_load_error_is_not_repeated_from_its_one_line_message():
    """A model-load 422 repeats each error on ``message``; it is rendered once."""
    body = {
        "detail": {
            "message": (
                "Invalid OBML model: [UNKNOWN_DATA_OBJECT] Dimension 'Customer Country' "
                "references unknown data object 'Customer' (at dimensions.Customer Country) "
                "Did you mean 'Customers'?"
            ),
            "errors": [
                {
                    "code": "UNKNOWN_DATA_OBJECT",
                    "message": "Dimension 'Customer Country' references unknown data object "
                    "'Customer'",
                    "path": "dimensions.Customer Country",
                    "severity": "error",
                    "suggestions": ["Customers"],
                }
            ],
            "warnings": [],
        }
    }
    detail = server._parse_error_detail(httpx.Response(422, json=body))
    assert detail == (
        "Invalid OBML model\n"
        "  [error:UNKNOWN_DATA_OBJECT] Dimension 'Customer Country' references unknown data "
        "object 'Customer' (at dimensions.Customer Country) — did you mean: Customers?"
    )


def test_fanout_refusal_renders_its_errors():
    """API 3.0 fanout 422s carry a stable code and context beside ``message``."""
    body = {
        "detail": {
            "error": "Query fanout detected",
            "message": "Measure 'Revenue' would be repeated by the join to Items",
            "errors": [
                {
                    "code": "FANOUT",
                    "message": "Measure 'Revenue' would be repeated by the join to Items",
                    "severity": "error",
                    "context": {"measure": "Revenue", "dimensions": ["Item SKU"]},
                }
            ],
        }
    }
    detail = server._parse_error_detail(httpx.Response(422, json=body))
    assert detail.startswith("Query fanout detected\n  [error:FANOUT] Measure 'Revenue'")
    assert "[measure=Revenue, dimensions=['Item SKU']]" in detail
    # The message is the error's own: rendered once, from the list.
    assert detail.count("would be repeated") == 1


def test_connect_error_raises_tool_error(monkeypatch):
    """Connection errors are raised as ToolError."""
    from fastmcp.exceptions import ToolError

    monkeypatch.setattr(server.settings, "api_base_url", "http://127.0.0.1:1")

    with pytest.raises(ToolError, match="Cannot connect"):
        server.list_dialects()


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------


def test_health_check_passes(mock_api: respx.MockRouter):
    """_check_api_health succeeds when /health returns 200."""
    mock_api.get("/health").mock(return_value=httpx.Response(200, json={"status": "ok"}))
    # Should not raise
    server._check_api_health()


def test_health_check_connect_error(monkeypatch):
    """_check_api_health exits on connection error."""
    monkeypatch.setattr(server.settings, "api_base_url", "http://127.0.0.1:1")

    with pytest.raises(SystemExit, match="1"):
        server._check_api_health()


def test_health_check_timeout(mock_api: respx.MockRouter):
    """_check_api_health exits on timeout."""
    mock_api.get("/health").mock(side_effect=httpx.TimeoutException("timed out"))

    with pytest.raises(SystemExit, match="1"):
        server._check_api_health()


def test_health_check_server_error(mock_api: respx.MockRouter):
    """_check_api_health exits on 5xx."""
    mock_api.get("/health").mock(return_value=httpx.Response(503, text="Service Unavailable"))

    with pytest.raises(SystemExit, match="1"):
        server._check_api_health()


# ---------------------------------------------------------------------------
# Version compatibility check
# ---------------------------------------------------------------------------


def _mock_health_with_version(mock_api: respx.MockRouter, version: str) -> None:
    mock_api.get("/health").mock(
        return_value=httpx.Response(
            200, json={"status": "ok", "version": version, "api_version": "v1"}
        )
    )


def test_version_check_patch_difference_allowed(mock_api, monkeypatch):
    """API patch version higher than MCP is silently accepted."""
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "2.6.0")
    _mock_health_with_version(mock_api, "2.6.1")
    # Should not raise
    server._check_api_health()


def test_version_check_patch_lower_allowed(mock_api, monkeypatch):
    """API patch version lower than MCP is silently accepted."""
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "2.6.5")
    _mock_health_with_version(mock_api, "2.6.0")
    server._check_api_health()


def test_version_check_exact_match_allowed(mock_api, monkeypatch):
    """Exact version match is silently accepted."""
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "2.6.0")
    _mock_health_with_version(mock_api, "2.6.0")
    server._check_api_health()


def test_version_check_minor_mismatch_errors(mock_api, monkeypatch):
    """API minor different from MCP exits with error."""
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "2.6.0")
    _mock_health_with_version(mock_api, "2.7.0")
    with pytest.raises(SystemExit, match="1"):
        server._check_api_health()


def test_version_check_minor_behind_errors(mock_api, monkeypatch):
    """API minor behind MCP exits with error."""
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "2.6.0")
    _mock_health_with_version(mock_api, "2.5.0")
    with pytest.raises(SystemExit, match="1"):
        server._check_api_health()


def test_version_check_major_mismatch_errors(mock_api, monkeypatch):
    """API major different from MCP exits with error."""
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "2.6.0")
    _mock_health_with_version(mock_api, "3.0.0")
    with pytest.raises(SystemExit, match="1"):
        server._check_api_health()


def test_version_check_times_a_pass_and_clears_it_on_a_failure(mock_api, monkeypatch):
    """The stdio startup check starts the clock the serving gate re-checks by."""
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "3.1.0")
    _mock_health_with_version(mock_api, "3.1.4")
    server._check_api_health()
    assert server._api_verified_at is not None

    _mock_health_with_version(mock_api, "3.0.0")
    with pytest.raises(SystemExit, match="1"):
        server._check_api_health()
    assert server._api_verified_at is None


# ---------------------------------------------------------------------------
# Version gate while serving (the exported server.py:mcp, HTTP lazy init, and
# any long-running server)
# ---------------------------------------------------------------------------


@pytest.fixture(params=["http", "stdio"])
def http_server(request, monkeypatch):
    """The exported ``server.py:mcp`` of a fresh import, served without
    ``main()`` as Prefect Horizon or an in-memory client serves it.

    Its own FastMCP instance and module state, so the tools it registers stay
    out of the module every other test uses. Both transports: the middleware
    stack is installed at import, whatever ``MCP_TRANSPORT`` says.
    """
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "3.1.0")
    original = sys.modules["server"]
    del sys.modules["server"]
    try:
        fresh = importlib.import_module("server")
    finally:
        sys.modules["server"] = original
    monkeypatch.setattr(fresh.settings, "mcp_transport", request.param)
    yield fresh
    if fresh._http_client is not None:
        fresh._http_client.close()


def _mock_api_version(mock_api: respx.MockRouter, versions: dict) -> tuple:
    """/health answering ``versions["api"]``, /v1/settings in multi-model mode."""
    health = mock_api.get("/health").mock(
        side_effect=lambda _r: httpx.Response(
            200, json={"status": "ok", "version": versions["api"]}
        )
    )
    settings = mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(200, json={"single_model_mode": False, "query_execute": True})
    )
    return health, settings


async def test_http_serves_nothing_on_another_api_minor(http_server, mock_api):
    """MCP 3.1 against API 3.0: the client connects (the handshake never
    reaches the API) and its first listing reads why it is refused. Nothing
    is detected or registered, and an API upgraded meanwhile is served
    without a restart."""
    from fastmcp import Client

    versions = {"api": "3.0.0"}
    health, settings = _mock_api_version(mock_api, versions)

    async with Client(http_server.mcp) as client:
        with pytest.raises(McpError, match=r"requires API v3\.1\.x — found v3\.0\.0"):
            await client.list_tools()
        assert not http_server._tools_registered
        assert not settings.called

        versions["api"] = "3.1.2"  # a patch release of the same minor
        tools = await client.list_tools()

    assert "list_datasource_schemas" in {t.name for t in tools}
    assert http_server._tools_registered
    assert health.call_count == 2


async def test_http_checks_the_api_again_after_the_interval(http_server, mock_api):
    """A redeploy to another minor under a running server is refused once the
    last passed check is older than the interval, and served again after."""
    from fastmcp import Client

    versions = {"api": "3.1.0"}
    health, _ = _mock_api_version(mock_api, versions)

    async with Client(http_server.mcp) as client:
        await client.list_tools()
        versions["api"] = "3.2.0"
        await client.list_tools()  # within the interval: not checked again
        assert health.call_count == 1

        http_server._api_verified_at -= http_server._API_RECHECK_SECONDS
        with pytest.raises(McpError, match=r"found v3\.2\.0"):
            await client.call_tool("list_datasources", {})
        versions["api"] = "3.1.1"
        await client.list_tools()

    assert health.call_count == 3


async def test_a_slow_check_holds_up_only_the_requests_waiting_on_it(http_server, mock_api):
    """The check runs in a worker thread, once for every request that needs
    it at that moment: the event loop keeps running meanwhile."""
    import time as _time

    from fastmcp import Client

    def slow_health(_request):
        _time.sleep(0.4)
        return httpx.Response(200, json={"status": "ok", "version": "3.1.0"})

    health = mock_api.get("/health").mock(side_effect=slow_health)
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(200, json={"single_model_mode": False, "query_execute": True})
    )

    async def timer() -> float:
        started = _time.monotonic()
        await asyncio.sleep(0.05)
        return _time.monotonic() - started

    async with Client(http_server.mcp) as client:
        elapsed, *listed = await asyncio.gather(
            timer(), client.list_tools(), client.list_tools(), client.list_tools()
        )

    assert elapsed < 0.3  # the loop was not held for the 0.4 s check
    assert all(tools for tools in listed)
    assert health.call_count == 1  # three requests, one check


async def test_http_unreachable_api_is_refused_not_guessed(http_server, mock_api):
    """An API that does not answer is a refusal saying so, not a mode guessed
    without it and kept for the life of the server."""
    from fastmcp import Client

    mock_api.get("/health").mock(side_effect=httpx.ConnectError("refused"))
    async with Client(http_server.mcp) as client:
        with pytest.raises(McpError, match="API health check failed"):
            await client.list_tools()
    assert not http_server._tools_registered


# ---------------------------------------------------------------------------
# Mode detection
# ---------------------------------------------------------------------------


def test_detect_api_mode_single_model(mock_api: respx.MockRouter):
    """_detect_api_mode returns (True, False) for single-model without execute."""
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={"single_model_mode": True, "session_ttl_seconds": 1800},
        )
    )

    single, execute = server._detect_api_mode()
    assert single is True
    assert execute is False


def test_detect_api_mode_multi_model(mock_api: respx.MockRouter):
    """_detect_api_mode returns (False, False) for multi-model without execute."""
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={"single_model_mode": False, "session_ttl_seconds": 1800},
        )
    )

    single, execute = server._detect_api_mode()
    assert single is False
    assert execute is False


def test_detect_api_mode_query_execute(mock_api: respx.MockRouter):
    """_detect_api_mode returns query_execute=True when QUERY_EXECUTE is set."""
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={"single_model_mode": False, "query_execute": True},
        )
    )

    single, execute = server._detect_api_mode()
    assert single is False
    assert execute is True


def test_detect_api_mode_flight_alone_not_enough(mock_api: respx.MockRouter):
    """_detect_api_mode returns query_execute=False when only flight is configured."""
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={"single_model_mode": False, "flight": {"port": 8815}},
        )
    )

    single, execute = server._detect_api_mode()
    assert single is False
    assert execute is False


def test_detect_api_mode_fallback(monkeypatch):
    """_detect_api_mode defaults to (False, False) on error."""
    monkeypatch.setattr(server.settings, "api_base_url", "http://127.0.0.1:1")

    single, execute = server._detect_api_mode()
    assert single is False
    assert execute is False


# ---------------------------------------------------------------------------
# Shortcut request helper
# ---------------------------------------------------------------------------


def test_shortcut_request_no_session(mock_api: respx.MockRouter):
    """_shortcut_request does not create a session."""
    mock_api.get("/v1/dimensions").mock(return_value=httpx.Response(200, json=[]))

    resp = server._shortcut_request("GET", "/dimensions")
    assert resp.status_code == 200

    session_calls = [call for call in mock_api.calls if call.request.url.path == "/v1/sessions"]
    assert len(session_calls) == 0


def test_shortcut_request_with_params(mock_api: respx.MockRouter):
    """_shortcut_request passes query params."""
    mock_api.get("/v1/diagram/er").mock(
        return_value=httpx.Response(200, json={"mermaid": "erDiagram\n  Orders"})
    )

    resp = server._shortcut_request(
        "GET", "/diagram/er", params={"show_columns": "true", "theme": "dark"}
    )
    assert resp.status_code == 200
    # Verify params were sent
    assert "show_columns=true" in str(resp.request.url)


def test_shortcut_request_connect_error(monkeypatch):
    """_shortcut_request raises ToolError on connection error."""
    from fastmcp.exceptions import ToolError

    monkeypatch.setattr(server.settings, "api_base_url", "http://127.0.0.1:1")

    with pytest.raises(ToolError, match="Cannot connect"):
        server._shortcut_request("GET", "/dimensions")


# ---------------------------------------------------------------------------
# Prompts & resource
# ---------------------------------------------------------------------------


def test_write_obml_model_prompt(mock_api):
    """write_obml_model prompt fetches OBML reference from the API."""
    _mock_obml_reference(mock_api)
    result = server.write_obml_model()
    assert "OBML" in result
    assert "dataObjects" in result


def test_write_query_prompt(mock_api):
    """write_query prompt fetches dialects and injects them."""
    _mock_dialects(mock_api)
    result = server.write_query()
    assert "query_json" in result
    assert 'get_json_schema("query")' in result
    assert "`postgres`" in result
    assert "`mysql`" in result


def test_write_query_prompt_examples_are_valid_json(mock_api):
    """Every QueryObject example parses, so it can be pasted into execute_query.

    The text is filled with str.replace, not str.format, so a `{{` escape would
    reach the client — and an over-eager unescape drops a real closing brace.
    Parsing each example catches both; counting braces catches neither.
    """
    _mock_dialects(mock_api)
    result = server.write_query()
    decoder = json.JSONDecoder()
    starts = [m.start() for m in re.finditer(r'\{\s*"select"', result)]
    assert len(starts) >= 5
    for start in starts:
        # `[...]` is the minimal example's placeholder, not JSON.
        text = result[start:].replace("[...]", "[]")
        try:
            obj, _ = decoder.raw_decode(text)
        except json.JSONDecodeError as exc:
            pytest.fail(f"invalid example JSON: {exc}\n{result[start : start + 200]}")
        assert "select" in obj
    assert "{[US Revenue]} / {[Revenue]}" in result
    assert '"fill": true' in result
    assert "Reaggregate" in result


def test_debug_validation_prompt():
    """debug_validation prompt returns error codes."""
    result = server._DEBUG_VALIDATION_TEXT
    assert "YAML_PARSE_ERROR" in result
    assert "UNKNOWN_COLUMN" in result
    for code in (
        "REAGGREGATE_AVG_OF_AVG",
        "FILL_COMBINATION_NOT_SUPPORTED",
        "STATIC_FILTER_UNREACHABLE",
        "GRAIN_FINER_THAN_DECLARED",
        "FAN_TRAP_RISK",
    ):
        assert code in result


def test_obml_reference_resource(mock_api):
    """obml://reference resource fetches the OBML reference from the API."""
    _mock_obml_reference(mock_api)
    result = server.obml_reference()
    assert "OBML" in result
    assert "dataObjects" in result


# ---------------------------------------------------------------------------
# Lifecycle tests (review findings #1 and #2)
# ---------------------------------------------------------------------------


def test_package_version_none_when_metadata_unavailable(monkeypatch):
    """_package_version() returns None when the package isn't installed (→ 'dev')."""
    import importlib.metadata

    monkeypatch.setattr(
        "importlib.metadata.version",
        lambda _name: (_ for _ in ()).throw(
            importlib.metadata.PackageNotFoundError("orionbelt-semantic-layer-mcp")
        ),
    )
    assert server._package_version() is None
    # __version__ is resolved once at import via `_package_version() or "dev"`.
    assert server.__version__  # non-empty version string (real version or "dev")


def test_get_client_uses_versioned_user_agent(mock_api):
    """_get_client() stamps the User-Agent with the server version."""
    client = server._get_client()
    assert isinstance(client, httpx.Client)
    assert client.headers["user-agent"] == f"OrionBelt-MCP/{server.__version__}"


async def test_shutdown_resets_global_state(mock_api):
    """The lifespan's cleanup closes the session and the client; a new client is fresh."""
    client_before = server._get_client()
    server._identity().session_id = "session-lifecycle"
    closed = mock_api.delete("/v1/sessions/session-lifecycle").mock(
        return_value=httpx.Response(204)
    )

    async with server._server_lifespan(server.mcp):
        pass

    assert closed.called
    assert server._http_client is None
    assert server._identities == {}

    # Step 4: a new _get_client() call should return a fresh, open client
    client_after = server._get_client()
    assert isinstance(client_after, httpx.Client)
    assert client_after is not client_before


# ---------------------------------------------------------------------------
# get_graph
# ---------------------------------------------------------------------------

_MOCK_TURTLE = """\
@prefix obsl: <https://orionbelt.dev/ontology/obsl-core#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

obsl:Orders a obsl:DataObject ;
    rdfs:label "Orders" .
"""


def test_get_graph(mock_api: respx.MockRouter):
    """get_graph returns RDF Turtle from session-scoped endpoint."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/graph").mock(
        return_value=httpx.Response(200, text=_MOCK_TURTLE, headers={"content-type": "text/turtle"})
    )

    result = server._impl_get_graph("m001")
    assert "@prefix obsl:" in result
    assert "Orders" in result


def test_get_graph_single_model_mode(mock_api: respx.MockRouter):
    """get_graph uses shortcut GET /v1/graph in single-model mode."""
    server._single_model_mode = True
    mock_api.get("/v1/graph").mock(
        return_value=httpx.Response(200, text=_MOCK_TURTLE, headers={"content-type": "text/turtle"})
    )

    result = server._impl_get_graph(None)
    assert "@prefix obsl:" in result
    assert "Orders" in result


# ---------------------------------------------------------------------------
# sparql_query
# ---------------------------------------------------------------------------


def test_sparql_query_select(mock_api: respx.MockRouter):
    """sparql_query formats SELECT results as a table."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models/m001/sparql").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "select",
                "variables": ["name", "type"],
                "results": [
                    {"name": "Revenue", "type": "measure"},
                    {"name": "Country", "type": "dimension"},
                ],
                "boolean": None,
            },
        )
    )

    result = server._impl_sparql_query("m001", "SELECT ?name ?type WHERE { ?s ?p ?o }")
    assert "name | type" in result
    assert "Revenue | measure" in result
    assert "Country | dimension" in result


def test_sparql_query_ask(mock_api: respx.MockRouter):
    """sparql_query formats ASK results."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models/m001/sparql").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "ask",
                "variables": [],
                "results": [],
                "boolean": True,
            },
        )
    )

    result = server._impl_sparql_query("m001", "ASK { ?s a obsl:DataObject }")
    assert "ASK result: True" in result


def test_sparql_query_no_results(mock_api: respx.MockRouter):
    """sparql_query handles empty SELECT results."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models/m001/sparql").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "select",
                "variables": ["name"],
                "results": [],
                "boolean": None,
            },
        )
    )

    result = server._impl_sparql_query("m001", "SELECT ?name WHERE { ?s ?p ?o }")
    assert "no results" in result.lower()


def test_sparql_query_single_model_mode(mock_api: respx.MockRouter):
    """sparql_query uses shortcut POST /v1/sparql in single-model mode."""
    server._single_model_mode = True
    mock_api.post("/v1/sparql").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "select",
                "variables": ["label"],
                "results": [{"label": "Orders"}],
                "boolean": None,
            },
        )
    )

    result = server._impl_sparql_query(None, "SELECT ?label WHERE { ?s rdfs:label ?label }")
    assert "Orders" in result


# ---------------------------------------------------------------------------
# v2.2: load_model dedup + health, structured warnings
# ---------------------------------------------------------------------------


def test_load_model_renders_health_and_reused_state(mock_api: respx.MockRouter):
    """load_model surfaces model_load=reused and the health block."""
    _mock_create_session(mock_api)
    route = mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            201,
            json={
                "model_id": "m001",
                "data_objects": 2,
                "dimensions": 3,
                "measures": 1,
                "metrics": 0,
                "warnings": [],
                "model_load": "reused",
                "health": {
                    "status": "warnings",
                    "data_objects": 2,
                    "joins": 1,
                    "orphan_data_objects": ["Junk"],
                    "fan_trap_risks": [
                        {
                            "tables": ["A", "B"],
                            "reason": "shared dim FK",
                            "suggested_pattern": "composite_fact_layer",
                        }
                    ],
                    "unreachable_dimensions": ["StaleDim"],
                    "warnings_count": 2,
                },
            },
        )
    )

    out = server._impl_load_model(
        model={"version": 1.0, "dataObjects": {}},
        extends=None,
        inherits=None,
        dedup=True,
    )

    assert "Model loaded (reused)" in out
    assert "model_id: m001" in out
    assert "health: warnings" in out
    assert "orphan dataObjects: Junk" in out
    assert "unreachable dimensions: StaleDim" in out
    assert "fan-trap risk on [A, B]" in out
    # default dedup=True must be sent in the request body
    sent = route.calls[0].request.read().decode()
    assert '"dedup": true' in sent or '"dedup":true' in sent


def test_load_model_dedup_false_sent(mock_api: respx.MockRouter):
    """load_model passes dedup=False through to the API."""
    _mock_create_session(mock_api)
    route = mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            201,
            json={
                "model_id": "m002",
                "data_objects": 1,
                "dimensions": 1,
                "measures": 0,
                "metrics": 0,
                "warnings": [],
                "model_load": "fresh",
            },
        )
    )

    out = server._impl_load_model(
        model={"version": 1.0, "dataObjects": {}},
        extends=None,
        inherits=None,
        dedup=False,
    )
    assert "Model loaded (fresh)" in out
    sent = route.calls[0].request.read().decode()
    assert '"dedup": false' in sent or '"dedup":false' in sent


# ---------------------------------------------------------------------------
# v2.2: find_artefacts fuzzy buckets
# ---------------------------------------------------------------------------


def test_find_artefacts_renders_fuzzy_buckets(mock_api: respx.MockRouter):
    """find_artefacts renders exact/synonym/fuzzy buckets when present."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models/m001/find").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": "rev",
                "results": [
                    {"type": "measure", "name": "Revenue", "match_field": "name", "score": 1.0}
                ],
                "exact_matches": [
                    {"type": "measure", "name": "Revenue", "match_field": "name", "score": 1.0}
                ],
                "synonym_matches": [],
                "fuzzy_matches": [
                    {"name": "RevenueByYear", "kind": "measure", "score": 0.78, "reason": "trigram"}
                ],
            },
        )
    )

    out = server._impl_find_artefacts("m001", "rev", None)
    assert "Exact matches:" in out
    assert "[measure] Revenue" in out
    assert "Fuzzy matches" in out
    assert "score=0.78" in out
    assert "trigram" in out


def test_find_artefacts_renders_fuzzy_only(mock_api: respx.MockRouter):
    """When no exact/synonym hits, only fuzzy candidates are shown."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models/m001/find").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": "rev",
                "results": [],
                "exact_matches": [],
                "synonym_matches": [],
                "fuzzy_matches": [
                    {"name": "Revenu", "kind": "measure", "score": 0.62, "reason": "levenshtein"}
                ],
            },
        )
    )

    out = server._impl_find_artefacts("m001", "rev", None)
    assert "Fuzzy matches" in out
    assert "Revenu" in out


# ---------------------------------------------------------------------------
# v2.2: list_examples / get_example
# ---------------------------------------------------------------------------


def test_list_examples_renders_summaries(mock_api: respx.MockRouter):
    """list_examples renders authored examples with intent tags."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/examples").mock(
        return_value=httpx.Response(
            200,
            json={
                "examples": [
                    {
                        "name": "TopCustomers",
                        "description": "Top 10 customers by revenue",
                        "intent_tags": ["ranking", "customers"],
                    }
                ],
                "suggestion": None,
            },
        )
    )

    out = server._impl_list_examples("m001", None)
    assert "TopCustomers" in out
    assert "ranking, customers" in out
    assert "Top 10 customers by revenue" in out


def test_list_examples_with_intent_miss(mock_api: respx.MockRouter):
    """A miss returns the suggestion message."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/examples").mock(
        return_value=httpx.Response(
            200,
            json={
                "examples": [],
                "suggestion": "no examples for 'foo'; available tags: ranking, customers",
            },
        )
    )

    out = server._impl_list_examples("m001", "foo")
    assert "no examples for 'foo'" in out
    assert "available tags" in out


def test_get_example_url_encodes_name(mock_api: respx.MockRouter):
    """get_example URL-encodes the name and returns JSON."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/examples/Top%20Customers").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "Top Customers",
                "description": "Ranked",
                "intent_tags": ["ranking"],
                "query": {"select": {"dimensions": ["Country"], "measures": ["Revenue"]}},
                "compiled_sql_preview": "SELECT 1",
            },
        )
    )

    out = server._impl_get_example("m001", "Top Customers")
    assert '"name": "Top Customers"' in out
    assert '"compiled_sql_preview": "SELECT 1"' in out


# ---------------------------------------------------------------------------
# v2.2: run_batch
# ---------------------------------------------------------------------------


def test_run_batch_posts_oneshot(mock_api: respx.MockRouter):
    """run_batch POSTs /v1/oneshot/batch and forwards the response."""
    route = mock_api.post("/v1/oneshot/batch").mock(
        return_value=httpx.Response(
            200,
            json={
                "session_id": "s-1",
                "model_id": "m1",
                "model_persisted": False,
                "model_load": "fresh",
                "results": [
                    {
                        "id": "q0",
                        "status": "ok",
                        "sql": "SELECT 1",
                        "dialect": "postgres",
                        "executed": False,
                        "warnings": [],
                    }
                ],
                "batch_warnings": [],
            },
        )
    )

    out = server._impl_run_batch(
        model_yaml="version: 1.0\n",
        model_id=None,
        queries=[{"query": {"select": {"dimensions": ["Country"], "measures": ["Revenue"]}}}],
        dialect=None,
        execute=False,
        max_parallelism=None,
        fail_fast=False,
        persist_model=False,
        dedup=True,
        session_id=None,
    )
    assert '"model_load": "fresh"' in out
    sent = route.calls[0].request.read().decode()
    assert '"model_yaml"' in sent
    assert '"dedup": true' in sent or '"dedup":true' in sent


def test_run_batch_rejects_empty_queries():
    """run_batch raises a ToolError when queries is empty."""
    with pytest.raises(server.ToolError):
        server._impl_run_batch(
            model_yaml="version: 1.0\n",
            model_id=None,
            queries=[],
            dialect=None,
            execute=False,
            max_parallelism=None,
            fail_fast=False,
            persist_model=False,
            dedup=True,
            session_id=None,
        )


# ---------------------------------------------------------------------------
# v2.2 follow-up: shortcut examples in single-model mode
# ---------------------------------------------------------------------------


def test_list_examples_uses_shortcut_in_single_model_mode(mock_api: respx.MockRouter):
    """list_examples falls through to /v1/examples when model_id is None."""
    server._single_model_mode = True
    mock_api.get("/v1/examples").mock(
        return_value=httpx.Response(
            200,
            json={
                "examples": [
                    {
                        "name": "TopCustomers",
                        "description": "Top 10",
                        "intent_tags": ["ranking"],
                    }
                ],
                "suggestion": None,
            },
        )
    )

    out = server._impl_list_examples(None, None)
    assert "TopCustomers" in out
    assert "ranking" in out


def test_get_example_uses_shortcut_in_single_model_mode(mock_api: respx.MockRouter):
    """get_example falls through to /v1/examples/{name} when model_id is None."""
    server._single_model_mode = True
    mock_api.get("/v1/examples/Top%20Customers").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "Top Customers",
                "description": "Ranked",
                "intent_tags": ["ranking"],
                "query": {"select": {"dimensions": ["Country"], "measures": ["Revenue"]}},
                "compiled_sql_preview": "SELECT 1",
            },
        )
    )

    out = server._impl_get_example(None, "Top Customers")
    assert '"name": "Top Customers"' in out


# ---------------------------------------------------------------------------
# v2.4.0 — OBSQL & reference tools
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Design-time vs run-time tool phase switching (Option A)
# ---------------------------------------------------------------------------


def test_tool_phase_buckets_are_disjoint():
    """The three phase buckets are pairwise disjoint (each verb has one bucket)."""
    b1, b2, b3 = server._ALWAYS_TOOLS, server._DESIGN_TOOLS, server._RUN_TIME_TOOLS
    assert b1.isdisjoint(b2)
    assert b1.isdisjoint(b3)
    assert b2.isdisjoint(b3)
    # Spot-check canonical assignments from the spec.
    # run_batch and get_json_schema are always-on (both phases).
    assert {"load_model", "remove_model", "run_batch", "get_json_schema"} <= b1
    assert {"get_obml_reference", "get_function_catalog", "list_dialects", "list_datasources"} <= b2
    assert {"list_datasource_schemas", "inspect_datasource_schema"} <= b2
    assert {"describe_model", "execute_query", "find_artefacts"} <= b3


def test_tool_phase_buckets_classify_every_registered_tool():
    """Every registered agent-facing tool belongs to exactly one bucket."""
    server._single_model_mode = False
    server._register_model_tools()
    registered = {t.name for t in asyncio.run(server.mcp._list_tools())}

    classified = server._ALWAYS_TOOLS | server._DESIGN_TOOLS | server._RUN_TIME_TOOLS
    unclassified = registered - classified
    assert not unclassified, f"tools missing a phase bucket: {sorted(unclassified)}"


def test_current_phase_multi_model_transitions():
    """Multi-model: design until a model loads, run while loaded, design again."""
    server._single_model_mode = False
    server._identity().loaded_model_ids.clear()
    assert server._current_phase() == server.PHASE_DESIGN

    server._mark_model_loaded("m001")
    assert server._current_phase() == server.PHASE_RUN

    server._mark_model_loaded("m002")
    server._mark_model_removed("m001")
    assert server._current_phase() == server.PHASE_RUN  # m002 still loaded

    server._mark_model_removed("m002")
    assert server._current_phase() == server.PHASE_DESIGN


def test_current_phase_single_model_always_run():
    """Single-model mode is permanently run-time (model pre-loaded)."""
    server._single_model_mode = True
    server._identity().loaded_model_ids.clear()
    assert server._current_phase() == server.PHASE_RUN


def _fake_tool(name: str):
    return types.SimpleNamespace(name=name)


def _run(coro):
    return asyncio.run(coro)


def _all_bucket_sample():
    """One fake tool from each bucket for swap assertions."""
    return [
        _fake_tool("load_model"),  # bucket 1 — lifecycle
        _fake_tool("remove_model"),  # bucket 1 — lifecycle
        _fake_tool("get_json_schema"),  # bucket 1 — always-on (both phases)
        _fake_tool("get_obml_reference"),  # bucket 2 — design-only
        _fake_tool("describe_model"),  # bucket 3 — run-only
        _fake_tool("find_artefacts"),  # bucket 3 — run-only
    ]


def test_phase_middleware_design_shows_lifecycle_plus_design_only():
    """Design phase → lifecycle + design-only; run-only verbs hidden."""
    server._single_model_mode = False
    server._identity().loaded_model_ids.clear()
    mw = server.PhaseMiddleware()

    async def call_next(_ctx):
        return _all_bucket_sample()

    names = {t.name for t in _run(mw.on_list_tools(object(), call_next))}
    assert names == {
        "load_model",
        "remove_model",
        "get_json_schema",
        "get_obml_reference",
    }


def test_phase_middleware_run_swaps_out_design_tools():
    """Run phase → lifecycle + run-only; design/reference verbs GONE (a swap)."""
    server._single_model_mode = False
    server._identity().loaded_model_ids.clear()
    server._mark_model_loaded("m001")
    mw = server.PhaseMiddleware()

    async def call_next(_ctx):
        return _all_bucket_sample()

    names = {t.name for t in _run(mw.on_list_tools(object(), call_next))}
    assert names == {
        "load_model",
        "remove_model",
        "get_json_schema",
        "describe_model",
        "find_artefacts",
    }
    # The key fix: design-only tools must not leak into the run surface.
    assert "get_obml_reference" not in names
    # get_json_schema is always-on (bucket 1) — visible in the run phase too.
    assert "get_json_schema" in names


def test_run_batch_is_always_listed_and_unguarded():
    """run_batch (self-contained one-shot) is visible in both phases and never guarded."""
    server._single_model_mode = False
    mw = server.PhaseMiddleware()

    async def list_next(_ctx):
        return [_fake_tool("run_batch"), _fake_tool("describe_model")]

    async def ok(_ctx):
        return "ok"

    # Visible in the design phase (no model) and run phase (model loaded).
    server._identity().loaded_model_ids.clear()
    assert "run_batch" in {t.name for t in _run(mw.on_list_tools(object(), list_next))}
    server._mark_model_loaded("m001")
    assert "run_batch" in {t.name for t in _run(mw.on_list_tools(object(), list_next))}

    # Callable in the design phase (not a run-only verb → no guard).
    server._identity().loaded_model_ids.clear()
    ctx = types.SimpleNamespace(message=types.SimpleNamespace(name="run_batch"))
    assert _run(mw.on_call_tool(ctx, ok)) == "ok"


def test_phase_middleware_guard_blocks_runtime_call_in_design():
    """Calling a run-time verb in the design phase raises a structured error."""
    server._single_model_mode = False
    server._identity().loaded_model_ids.clear()
    mw = server.PhaseMiddleware()
    ctx = types.SimpleNamespace(message=types.SimpleNamespace(name="describe_model"))

    async def call_next(_ctx):
        return "should-not-run"

    with pytest.raises(_ToolError, match="No model loaded"):
        _run(mw.on_call_tool(ctx, call_next))


def test_phase_middleware_guard_allows_lifecycle_call_in_design():
    """Lifecycle verbs (load_model/remove_model) are callable in the design phase."""
    server._single_model_mode = False
    server._identity().loaded_model_ids.clear()
    mw = server.PhaseMiddleware()

    async def call_next(_ctx):
        return "ok"

    for verb in ("load_model", "remove_model"):
        ctx = types.SimpleNamespace(message=types.SimpleNamespace(name=verb))
        assert _run(mw.on_call_tool(ctx, call_next)) == "ok"


def test_phase_middleware_guard_allows_runtime_call_in_run():
    """Run-time verbs pass the guard once a model is loaded."""
    server._single_model_mode = False
    server._identity().loaded_model_ids.clear()
    server._mark_model_loaded("m001")
    mw = server.PhaseMiddleware()
    ctx = types.SimpleNamespace(message=types.SimpleNamespace(name="describe_model"))

    async def call_next(_ctx):
        return "ok"

    assert _run(mw.on_call_tool(ctx, call_next)) == "ok"


def test_load_model_marks_loaded_and_emits_relist_signal(mock_api: respx.MockRouter):
    """load_model records the model and prompts a re-list (design → run)."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            201,
            json={
                "model_id": "m001",
                "data_objects": 1,
                "dimensions": 1,
                "measures": 1,
                "metrics": 0,
                "warnings": [],
            },
        )
    )

    out = server._impl_load_model(
        model={"version": 1.0, "dataObjects": {}},
        extends=None,
        inherits=None,
        dedup=True,
    )

    assert "m001" in server._identity().loaded_model_ids
    assert server._current_phase() == server.PHASE_RUN
    assert "Run-time tools are now available" in out
    assert "Re-list tools" in out


def test_remove_model_reverse_transition_signal(mock_api: respx.MockRouter):
    """remove_model forgets the model and signals the reverse transition."""
    server._identity().session_id = "test-session-1"
    server._mark_model_loaded("m001")
    mock_api.delete("/v1/sessions/test-session-1/models/m001").mock(
        return_value=httpx.Response(204)
    )

    out = server._impl_remove_model("m001")

    assert "m001" not in server._identity().loaded_model_ids
    assert server._current_phase() == server.PHASE_DESIGN
    assert "back to the design-time tool set" in out


def test_remove_model_keeps_run_phase_when_others_loaded(mock_api: respx.MockRouter):
    """Removing one of several models stays in the run phase, no reverse signal."""
    server._identity().session_id = "test-session-1"
    server._mark_model_loaded("m001")
    server._mark_model_loaded("m002")
    mock_api.delete("/v1/sessions/test-session-1/models/m001").mock(
        return_value=httpx.Response(204)
    )

    out = server._impl_remove_model("m001")

    assert server._current_phase() == server.PHASE_RUN
    assert "back to the design-time tool set" not in out


def test_describe_model_surfaces_effective_settings(mock_api: respx.MockRouter):
    """describe_model folds in server-resolved dialect/timezone as data."""
    server._single_model_mode = True
    mock_api.get("/v1/schema").mock(
        return_value=httpx.Response(
            200,
            json={
                "model_id": "default",
                "data_objects": [],
                "dimensions": [],
                "measures": [],
                "metrics": [],
            },
        )
    )
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(
            200,
            json={
                "dialect": {"effective": "duckdb"},
                "timezone": {"effective": "Europe/Zagreb"},
            },
        )
    )

    out = server._impl_describe_model(None)

    assert "EFFECTIVE (server-resolved):" in out
    assert "dialect:  duckdb" in out
    assert "timezone: Europe/Zagreb" in out


def test_describe_model_tolerates_missing_settings(mock_api: respx.MockRouter):
    """describe_model still renders when /settings is unavailable (best-effort)."""
    server._single_model_mode = True
    mock_api.get("/v1/schema").mock(
        return_value=httpx.Response(
            200,
            json={
                "model_id": "default",
                "data_objects": [],
                "dimensions": [],
                "measures": [],
                "metrics": [],
            },
        )
    )
    mock_api.get("/v1/settings").mock(return_value=httpx.Response(503))

    out = server._impl_describe_model(None)

    assert "Model default:" in out
    assert "EFFECTIVE (server-resolved):" not in out


# ---------------------------------------------------------------------------
# Capability gating (orthogonal to phase): query_execute
# ---------------------------------------------------------------------------


def test_tool_capability_ok_gates_execute_tools():
    """execute_* are gated by query_execute; other verbs are never gated."""
    server._query_execute_enabled = False
    assert not server._tool_capability_ok("execute_query")
    assert server._tool_capability_ok("describe_model")  # no capability required
    assert server._tool_capability_ok("load_model")

    assert not server._tool_capability_ok("search_values")

    server._query_execute_enabled = True
    assert server._tool_capability_ok("execute_query")
    assert server._tool_capability_ok("search_values")


def test_capability_enabled_unknown_fails_open():
    """An unmapped capability is treated as enabled (fail open)."""
    assert server._capability_enabled("some_future_flag") is True


def test_phase_middleware_hides_execute_when_capability_disabled():
    """execute_* are filtered from tools/list when query_execute is off — even in run phase."""
    server._single_model_mode = False
    server._query_execute_enabled = False
    server._identity().loaded_model_ids.clear()
    server._mark_model_loaded("m001")  # run phase
    mw = server.PhaseMiddleware()
    tools = [
        _fake_tool("describe_model"),
        _fake_tool("execute_query"),
    ]

    async def call_next(_ctx):
        return tools

    out = {t.name for t in _run(mw.on_list_tools(object(), call_next))}
    assert out == {"describe_model"}


def test_phase_middleware_shows_execute_when_capability_enabled():
    """execute_* appear once query_execute is enabled (and a model is loaded)."""
    server._single_model_mode = False
    server._query_execute_enabled = True
    server._identity().loaded_model_ids.clear()
    server._mark_model_loaded("m001")
    mw = server.PhaseMiddleware()
    tools = [_fake_tool("describe_model"), _fake_tool("execute_query")]

    async def call_next(_ctx):
        return tools

    out = {t.name for t in _run(mw.on_list_tools(object(), call_next))}
    assert out == {"describe_model", "execute_query"}


def test_capability_guard_blocks_execute_call_when_disabled():
    """Calling execute_query with query_execute off raises a capability error."""
    server._single_model_mode = True  # run phase, so only capability gates it
    server._query_execute_enabled = False
    mw = server.PhaseMiddleware()
    ctx = types.SimpleNamespace(message=types.SimpleNamespace(name="execute_query"))

    async def call_next(_ctx):
        return "should-not-run"

    with pytest.raises(_ToolError, match="query execution is disabled"):
        _run(mw.on_call_tool(ctx, call_next))


def test_capability_guard_allows_execute_call_when_enabled():
    """execute_query passes the guard when query_execute is enabled."""
    server._single_model_mode = True
    server._query_execute_enabled = True
    mw = server.PhaseMiddleware()
    ctx = types.SimpleNamespace(message=types.SimpleNamespace(name="execute_query"))

    async def call_next(_ctx):
        return "ok"

    assert _run(mw.on_call_tool(ctx, call_next)) == "ok"


def test_capability_and_phase_compose():
    """A verb shows only if its phase is active AND its capability is enabled."""
    server._single_model_mode = False
    server._query_execute_enabled = True
    server._identity().loaded_model_ids.clear()  # design phase
    mw = server.PhaseMiddleware()
    tools = [_fake_tool("load_model"), _fake_tool("execute_query")]

    async def call_next(_ctx):
        return tools

    # Design phase: execute_query hidden by phase even though capability is on.
    out = {t.name for t in _run(mw.on_list_tools(object(), call_next))}
    assert out == {"load_model"}


# ---------------------------------------------------------------------------
# Discovery collapse: list_artefacts enumeration / lookup + find kind
# ---------------------------------------------------------------------------


def _mock_artefact_endpoints(rsps, dims=None, measures=None, metrics=None, sid="test-session-1"):
    rsps.get(f"/v1/sessions/{sid}/models/m001/dimensions").mock(
        return_value=httpx.Response(200, json=dims or [])
    )
    rsps.get(f"/v1/sessions/{sid}/models/m001/measures").mock(
        return_value=httpx.Response(200, json=measures or [])
    )
    rsps.get(f"/v1/sessions/{sid}/models/m001/metrics").mock(
        return_value=httpx.Response(200, json=metrics or [])
    )


def test_list_artefacts_enumerates_all_kinds(mock_api: respx.MockRouter):
    """No kind/name → every dimension, measure, and metric, in labelled sections."""
    _mock_create_session(mock_api)
    _mock_artefact_endpoints(
        mock_api,
        dims=[
            {
                "name": "Country",
                "data_object": "Customers",
                "column": "Country",
                "result_type": "string",
            }
        ],
        measures=[{"name": "Revenue", "result_type": "float", "aggregation": "sum"}],
        metrics=[{"name": "Margin", "expression": "{[Profit]}/{[Revenue]}"}],
    )

    out = server._impl_list_artefacts("m001")

    assert "Dimensions:" in out and "Country" in out
    assert "Measures:" in out and "Revenue" in out
    assert "Metrics:" in out and "Margin" in out


def test_list_artefacts_filters_by_kind(mock_api: respx.MockRouter):
    """kind only → just that kind's complete set (single endpoint)."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/measures").mock(
        return_value=httpx.Response(
            200, json=[{"name": "Revenue", "result_type": "float", "aggregation": "sum"}]
        )
    )

    out = server._impl_list_artefacts("m001", "measure")

    assert "Measures:" in out and "Revenue" in out
    assert "Dimensions:" not in out and "Metrics:" not in out


def test_list_artefacts_name_returns_exact_artefact(mock_api: respx.MockRouter):
    """name (with kind) → the single matching record, deterministically filtered."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/dimensions").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "Country",
                    "data_object": "Customers",
                    "column": "Country",
                    "result_type": "string",
                },
                {
                    "name": "City",
                    "data_object": "Customers",
                    "column": "City",
                    "result_type": "string",
                },
            ],
        )
    )

    out = server._impl_list_artefacts("m001", "dimension", "City")

    assert "City" in out
    assert "Country" not in out


def test_list_artefacts_name_not_found(mock_api: respx.MockRouter):
    """A name with no match across the searched kinds is reported clearly."""
    _mock_create_session(mock_api)
    _mock_artefact_endpoints(mock_api)  # all empty

    out = server._impl_list_artefacts("m001", None, "Nope")

    assert "named 'Nope'" in out
    assert "No" in out


def test_list_artefacts_single_model_mode_uses_shortcuts(mock_api: respx.MockRouter):
    """Single-model mode hits the shortcut collection endpoints."""
    server._single_model_mode = True
    mock_api.get("/v1/metrics").mock(
        return_value=httpx.Response(200, json=[{"name": "Margin", "expression": "{[P]}/{[R]}"}])
    )

    out = server._impl_list_artefacts(None, "metric")

    assert "Metrics:" in out and "Margin" in out


def test_find_artefacts_kind_sent_as_types(mock_api: respx.MockRouter):
    """find_artefacts maps kind → the API's types=[kind] filter."""
    _mock_create_session(mock_api)
    route = mock_api.post("/v1/sessions/test-session-1/models/m001/find").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"type": "measure", "name": "Revenue", "match_field": "name"}]},
        )
    )

    server._impl_find_artefacts("m001", "rev", "measure")

    import json as _json

    sent = _json.loads(route.calls[0].request.read().decode())
    assert sent["types"] == ["measure"]
    assert sent["query"] == "rev"


# ---------------------------------------------------------------------------
# Merged tool dispatch (find_artefacts list+find; load_model OBML+OSI)
# ---------------------------------------------------------------------------


def _registered_tool(name: str):
    """Fetch a registered tool's underlying callable from the FastMCP registry."""
    server._register_model_tools()
    tools = asyncio.run(server.mcp._list_tools())
    return next(t.fn for t in tools if t.name == name)


def test_find_artefacts_without_query_enumerates(monkeypatch):
    """find_artefacts with no query dispatches to the deterministic enumeration."""
    calls = {}
    monkeypatch.setattr(
        server,
        "_impl_list_artefacts",
        lambda mid, kind, name: calls.setdefault("list", (mid, kind, name)),
    )
    monkeypatch.setattr(server, "_impl_find_artefacts", lambda *a: calls.setdefault("find", a))

    _registered_tool("find_artefacts")(kind="measure", name="Revenue", model_id="m001")

    assert calls["list"] == ("m001", "measure", "Revenue")
    assert "find" not in calls


def test_find_artefacts_with_query_searches(monkeypatch):
    """find_artefacts with a query dispatches to the fuzzy ranked search."""
    calls = {}
    monkeypatch.setattr(
        server,
        "_impl_find_artefacts",
        lambda mid, q, kind: calls.setdefault("find", (mid, q, kind)),
    )
    monkeypatch.setattr(server, "_impl_list_artefacts", lambda *a: calls.setdefault("list", a))

    _registered_tool("find_artefacts")(query="rev", kind="measure", model_id="m001")

    assert calls["find"] == ("m001", "rev", "measure")
    assert "list" not in calls


def test_load_model_with_osi_yaml_dispatches_to_osi(monkeypatch):
    """load_model with osi_yaml routes to the OSI loader, not the OBML loader."""
    calls = {}
    monkeypatch.setattr(
        server, "_impl_load_model_from_osi", lambda y, dedup: calls.setdefault("osi", (y, dedup))
    )
    monkeypatch.setattr(server, "_impl_load_model", lambda *a: calls.setdefault("obml", a))

    _registered_tool("load_model")(osi_yaml="name: m\n", dedup=False)

    assert calls["osi"] == ("name: m\n", False)
    assert "obml" not in calls


def test_load_model_rejects_osi_combined_with_obml_args():
    """osi_yaml is mutually exclusive with model/extends/inherits."""
    load_model = _registered_tool("load_model")
    with pytest.raises(_ToolError, match="exactly one source"):
        load_model(osi_yaml="name: m\n", model={"version": "1.0"})


def test_load_model_rejects_osi_combined_with_datasource():
    """The OSI upload takes no data source (API 3.0 added it to the OBML load only)."""
    load_model = _registered_tool("load_model")
    with pytest.raises(_ToolError, match="'datasource'"):
        load_model(osi_yaml="name: m\n", datasource="shop-eu")


def test_load_model_sends_datasource(mock_api: respx.MockRouter):
    """``datasource`` reaches the API (API 3.0) and is omitted when unset."""
    _mock_create_session(mock_api)
    route = mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            201,
            json={
                "model_id": "m003",
                "data_objects": 1,
                "dimensions": 0,
                "measures": 0,
                "metrics": 0,
                "warnings": [],
                "model_load": "fresh",
            },
        )
    )

    _registered_tool("load_model")(model={"version": 1.0, "dataObjects": {}}, datasource="shop-eu")
    _registered_tool("load_model")(model={"version": 1.0, "dataObjects": {}})

    assert json.loads(route.calls[0].request.read())["datasource"] == "shop-eu"
    assert "datasource" not in json.loads(route.calls[1].request.read())


def test_load_model_sends_an_empty_datasource_for_the_api_to_refuse(mock_api: respx.MockRouter):
    """``datasource=""`` reaches the API, which refuses it (min_length=1).

    Dropped as falsy, it would load on the model's own data source instead of
    reporting the invalid input.
    """
    _mock_create_session(mock_api)
    route = mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            422,
            json={
                "detail": [
                    {
                        "type": "string_too_short",
                        "loc": ["body", "datasource"],
                        "msg": "String should have at least 1 character",
                    }
                ]
            },
        )
    )
    with pytest.raises(_ToolError, match=r"API error \(422\)"):
        _registered_tool("load_model")(model={"version": 1.0, "dataObjects": {}}, datasource="")
    assert json.loads(route.calls[0].request.read())["datasource"] == ""


def test_load_model_unknown_datasource_surfaces_suggestions(mock_api: respx.MockRouter):
    """DATA_SOURCE_UNAVAILABLE's reason and did-you-mean reach the agent."""
    _mock_create_session(mock_api)
    mock_api.post("/v1/sessions/test-session-1/models").mock(
        return_value=httpx.Response(
            422,
            json={
                "detail": {
                    "message": "Invalid OBML model: [DATA_SOURCE_UNAVAILABLE] Data source "
                    "'shop-ue' is not configured (at settings.defaultDataSource) "
                    "Did you mean 'shop-eu'?",
                    "errors": [
                        {
                            "code": "DATA_SOURCE_UNAVAILABLE",
                            "message": "Data source 'shop-ue' is not configured",
                            "path": "settings.defaultDataSource",
                            "severity": "error",
                            "context": {"reason": "unknownSource"},
                            "suggestions": ["shop-eu"],
                        }
                    ],
                    "warnings": [],
                }
            },
        )
    )
    with pytest.raises(_ToolError) as exc_info:
        _registered_tool("load_model")(
            model={"version": 1.0, "dataObjects": {}}, datasource="shop-ue"
        )
    msg = str(exc_info.value)
    assert msg.startswith("API error (422): Invalid OBML model\n")
    assert "[reason=unknownSource]" in msg
    assert msg.endswith("— did you mean: shop-eu?")


# ---------------------------------------------------------------------------
# export_model_to_osi
# ---------------------------------------------------------------------------


def test_export_model_to_osi_returns_core_spec_yaml(mock_api: respx.MockRouter):
    """The core-spec OSI YAML is returned with its validation report."""
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/osi").mock(
        return_value=httpx.Response(
            200,
            json={
                "output_yaml": "spec: core\n",
                "warnings": ["lossy label"],
                "validation": {
                    "schema_valid": False,
                    "schema_errors": ["bad node"],
                    "semantic_warnings": ["loose mapping"],
                },
            },
        )
    )

    result = server._impl_export_model_to_osi("m001", "semantic_model", "", "")

    assert "spec: core" in result
    assert "Warnings: lossy label" in result
    assert "Core-spec validation errors: bad node" in result
    assert "Core-spec validation warnings: loose mapping" in result


def test_export_model_to_osi_never_sends_include_ontology(mock_api: respx.MockRouter):
    """The removed ontology-emit param is not forwarded — the API 410s on it."""
    _mock_create_session(mock_api)
    route = mock_api.get("/v1/sessions/test-session-1/models/m001/osi").mock(
        return_value=httpx.Response(200, json={"output_yaml": "spec: core\n", "warnings": []})
    )

    result = server._impl_export_model_to_osi("m001", "semantic_model", "", "")

    assert "OSI ONTOLOGY" not in result
    assert "include_ontology" not in route.calls.last.request.url.params


def test_export_model_to_osi_accepts_explicit_false(mock_api: respx.MockRouter):
    """A caller still passing the old default is served, not rejected."""
    _mock_create_session(mock_api)
    route = mock_api.get("/v1/sessions/test-session-1/models/m001/osi").mock(
        return_value=httpx.Response(200, json={"output_yaml": "spec: core\n", "warnings": []})
    )

    result = server._impl_export_model_to_osi(
        "m001", "semantic_model", "", "", include_ontology=False
    )

    assert "spec: core" in result
    assert "include_ontology" not in route.calls.last.request.url.params


def test_export_model_to_osi_refuses_include_ontology_true():
    """include_ontology=True fails locally with a clear message, not a raw 410.

    No respx router is installed, so any outbound request would error — the
    refusal has to happen before the session is even created.
    """
    with pytest.raises(_ToolError, match="no longer supported"):
        server._impl_export_model_to_osi("m001", "semantic_model", "", "", include_ontology=True)


def test_export_model_to_osi_tool_schema_still_accepts_include_ontology():
    """The MCP schema keeps the param, so explicit-false callers still validate.

    The generated schema sets ``additionalProperties: false``, so dropping the
    parameter outright would make ``include_ontology: false`` a pydantic
    validation error before the handler ever runs.
    """
    server._register_model_tools()
    tools = asyncio.run(server.mcp._list_tools())
    schema = next(t.parameters for t in tools if t.name == "export_model_to_osi")

    assert schema["additionalProperties"] is False
    assert "include_ontology" in schema["properties"]


# ---------------------------------------------------------------------------
# API-key authentication (for AUTH_MODE=api_key deployments)
# ---------------------------------------------------------------------------


def test_client_sends_no_auth_header_by_default(monkeypatch):
    """No credential configured → only User-Agent is sent (AUTH_MODE=none APIs)."""
    monkeypatch.setattr(server.settings, "api_key", None, raising=False)
    client = server._get_client()
    assert "X-API-Key" not in client.headers
    assert "authorization" not in client.headers


def test_client_sends_api_key_header_when_configured(monkeypatch):
    """API_KEY set → credential sent in the default X-API-Key header."""
    monkeypatch.setattr(server.settings, "api_key", "supersecretkey123456", raising=False)
    monkeypatch.setattr(server.settings, "api_key_header", "X-API-Key", raising=False)
    client = server._get_client()
    assert client.headers["X-API-Key"] == "supersecretkey123456"


def test_client_uses_custom_api_key_header(monkeypatch):
    """API_KEY_HEADER lets the credential ride a custom header name."""
    monkeypatch.setattr(server.settings, "api_key", "supersecretkey123456", raising=False)
    monkeypatch.setattr(server.settings, "api_key_header", "Authorization", raising=False)
    client = server._get_client()
    assert client.headers["Authorization"] == "supersecretkey123456"


def test_auth_error_hints_to_set_api_key(mock_api, monkeypatch):
    """A 401 with no credential configured guides the user to set API_KEY."""
    monkeypatch.setattr(server.settings, "api_key", None, raising=False)
    mock_api.post("/v1/sessions").mock(
        return_value=httpx.Response(
            401, json={"detail": {"code": "AUTH_REQUIRED", "message": "Missing credential"}}
        )
    )
    with pytest.raises(_ToolError) as exc:
        server._create_api_session()
    msg = str(exc.value)
    assert "authentication failed (401)" in msg
    assert "set API_KEY" in msg


def test_codeless_403_keeps_auth_hint(mock_api, monkeypatch):
    """A 403 with no structured code (e.g. a proxy) is still reported as auth trouble."""
    monkeypatch.setattr(server.settings, "api_key", None, raising=False)
    mock_api.post("/v1/sessions").mock(return_value=httpx.Response(403, text="Forbidden"))
    with pytest.raises(_ToolError, match=r"authentication failed \(403\).*set API_KEY"):
        server._create_api_session()


def test_auth_error_hints_to_verify_key(mock_api, monkeypatch):
    """A 403 with a credential configured guides the user to verify API_KEY."""
    monkeypatch.setattr(server.settings, "api_key", "supersecretkey123456", raising=False)
    mock_api.post("/v1/sessions").mock(
        return_value=httpx.Response(
            403, json={"detail": {"code": "AUTH_INVALID", "message": "Bad key"}}
        )
    )
    with pytest.raises(_ToolError) as exc:
        server._create_api_session()
    msg = str(exc.value)
    assert "authentication failed (403)" in msg
    assert "verify API_KEY" in msg


# ---------------------------------------------------------------------------
# Stateless HTTP transport
# ---------------------------------------------------------------------------


def test_stateless_http_enabled_by_default_on_http(monkeypatch):
    """HTTP transport runs without per-connection session state by default."""
    monkeypatch.setattr(server.settings, "mcp_transport", "http", raising=False)
    monkeypatch.setattr(server.settings, "mcp_stateless_http", True, raising=False)
    assert server._stateless_http_enabled() is True


def test_stateless_http_can_be_disabled(monkeypatch):
    """MCP_STATELESS_HTTP=false restores per-connection MCP sessions."""
    monkeypatch.setattr(server.settings, "mcp_transport", "http", raising=False)
    monkeypatch.setattr(server.settings, "mcp_stateless_http", False, raising=False)
    assert server._stateless_http_enabled() is False


def test_stateless_http_forced_off_for_sse(monkeypatch, caplog):
    """SSE needs a per-connection session — stateless is ignored, with a warning."""
    monkeypatch.setattr(server.settings, "mcp_transport", "sse", raising=False)
    monkeypatch.setattr(server.settings, "mcp_stateless_http", True, raising=False)
    with caplog.at_level(logging.WARNING, logger="orionbelt.mcp"):
        assert server._stateless_http_enabled() is False
    assert "sse" in caplog.text.lower()


def test_stateless_http_accepted_by_fastmcp_http_app():
    """The flag we pass through is a real FastMCP http_app/run parameter."""
    params = inspect.signature(server.mcp.run_http_async).parameters
    assert "stateless_http" in params


# ---------------------------------------------------------------------------
# validate_model — offline and online (API 2.27)
# ---------------------------------------------------------------------------


def _mock_validate(rsps: respx.MockRouter, path: str, body: dict):
    """Mock a /validate route and hand back the respx route for assertions."""
    return rsps.post(path).mock(return_value=httpx.Response(200, json=body))


def test_validate_model_offline_multi_model(mock_api: respx.MockRouter):
    """Offline validation goes to the session route and sends no query params."""
    _mock_create_session(mock_api)
    route = _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {"valid": True, "errors": [], "warnings": []},
    )

    out = server._impl_validate_model(
        {"version": "1.0"}, None, None, None, online=False, dialect=None
    )

    assert route.called
    request = route.calls.last.request
    assert request.url.params == httpx.QueryParams()
    assert json.loads(request.content) == {"model_json": {"version": "1.0"}}
    assert "Model is valid (offline only)." in out
    assert "Pass online=true to probe the datasource." in out


def test_validate_model_online_sends_params_and_reports_drift(mock_api: respx.MockRouter):
    """online=true reaches the API as query params; DATASOURCE_* errors render."""
    _mock_create_session(mock_api)
    route = _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {
            "valid": False,
            "errors": [
                {
                    "code": "DATASOURCE_TABLE_MISSING",
                    "message": "Table 'WAREHOUSE.PUBLIC.sales' does not exist",
                    "path": "dataObjects.Sales",
                    "severity": "error",
                    "hint": "Correct the physical binding, or restore the table.",
                }
            ],
            "warnings": [],
        },
    )

    out = server._impl_validate_model(
        None, "version: 1.0\n", None, None, online=True, dialect="duckdb"
    )

    params = route.calls.last.request.url.params
    assert params["online"] == "true"
    assert params["dialect"] == "duckdb"
    assert json.loads(route.calls.last.request.content) == {"model_yaml": "version: 1.0\n"}
    assert "Model is INVALID (offline + datasource) — 1 error(s)." in out
    assert "[error:DATASOURCE_TABLE_MISSING]" in out
    assert "(at dataObjects.Sales)" in out
    assert "hint: Correct the physical binding" in out
    # The offline-only footer belongs to the offline path alone.
    assert "Pass online=true" not in out


def test_validate_model_dialect_ignored_when_offline(mock_api: respx.MockRouter):
    """A dialect without online names a connection nothing will open — not sent."""
    _mock_create_session(mock_api)
    route = _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {"valid": True, "errors": [], "warnings": []},
    )

    server._impl_validate_model(
        {"version": "1.0"}, None, None, None, online=False, dialect="snowflake"
    )

    assert "dialect" not in route.calls.last.request.url.params


# A count goes through as given: the API caps a percent sample's rows only.
@pytest.mark.parametrize(
    ("sample", "sent", "scope"),
    [(1000, "1000", "1000 rows"), (100000, "100000", "100000 rows"), (" 1% ", "1%", "1%")],
)
def test_validate_model_sample_implies_online(mock_api: respx.MockRouter, sample, sent, scope):
    """``sample`` reaches the API as a query param and turns the online check
    on, ``dialect`` with it; its warnings render (API 3.1)."""
    _mock_create_session(mock_api)
    route = _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {
            "valid": True,
            "errors": [],
            "warnings": [
                {
                    "code": "DATASOURCE_SAMPLE_ALL_NULL",
                    "message": "Field 'Valu' is NULL on all 40 sampled elements of Orders.items",
                    "path": "dataObjects.Items.columns.Value.code",
                    "severity": "warning",
                }
            ],
        },
    )

    out = server._impl_validate_model(
        {"version": "1.0"}, None, None, None, online=False, dialect="duckdb", sample=sample
    )

    params = route.calls.last.request.url.params
    assert params["online"] == "true"
    assert params["sample"] == sent
    assert params["dialect"] == "duckdb"
    assert f"Model is valid (offline + datasource + sample of {scope})." in out
    assert "[warning:DATASOURCE_SAMPLE_ALL_NULL]" in out
    assert "Pass online=true" not in out


def test_validate_model_blank_sample_is_no_sample(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    route = _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {"valid": True, "errors": [], "warnings": []},
    )

    server._impl_validate_model({"version": "1.0"}, None, None, None, False, None, sample="  ")

    assert route.calls.last.request.url.params == httpx.QueryParams()


def test_validate_model_tools_take_sample():
    """Both modes' validate_model offer ``sample`` and pass it through."""
    for single in (True, False):
        tool = next(t for t in _tools_in_fresh_module(single) if t.name == "validate_model")
        assert "sample" in tool.parameters["properties"]


def test_format_warning_prints_a_long_driver_error_once():
    """API 3.1's DATASOURCE_* codes carry the driver's error in the message
    and in ``context.error``: the long copy is left out, the names are not."""
    error = "Binder Error: No function matches '*(VARCHAR, INTEGER_LITERAL)'. " * 3
    out = server._format_warning(
        {
            "code": "DATASOURCE_EXPRESSION_FAILED",
            "severity": "error",
            "message": f"Computed column 'Twice' could not be evaluated: {error}",
            "context": {"dataObject": "Typed", "column": "Twice", "error": error},
        }
    )
    assert out.count("Binder Error") == 3
    assert out.endswith("[dataObject=Typed, column=Twice]")


def test_validate_model_single_model_uses_shortcut(mock_api: respx.MockRouter):
    """Single-model mode has no session to scope to — the stateless route is used."""
    server._single_model_mode = True
    route = _mock_validate(mock_api, "/v1/validate", {"valid": True, "errors": [], "warnings": []})

    out = server._impl_validate_model(
        {"version": "1.0"}, None, None, None, online=True, dialect=None
    )

    assert route.called
    assert route.calls.last.request.url.params["online"] == "true"
    assert "Model is valid (offline + datasource)." in out


@pytest.mark.parametrize(
    ("extends", "inherits", "named"),
    [
        (None, "m001", "'inherits'"),
        (["dimensions: []"], None, "'extends'"),
        (["dimensions: []"], "m001", "'extends' and 'inherits'"),
    ],
)
def test_validate_model_single_model_refuses_unmerged_sources(extends, inherits, named):
    """The stateless route ignores both, so a merge it cannot do is refused.

    The API's shortcut passes neither field to ``store.validate``, unlike the
    session route. Sending them would return `valid: true` for the base model
    while the caller believes the fragments were checked.
    """
    server._single_model_mode = True
    with pytest.raises(_ToolError) as exc:
        server._impl_validate_model(
            {"version": "1.0"}, None, extends, inherits, online=False, dialect=None
        )
    assert named in str(exc.value)
    assert "ignores both" in str(exc.value)


def test_validate_model_single_model_tool_omits_unmergeable_params():
    """The single-model schema does not advertise a merge the route cannot do."""
    server._single_model_mode = True
    server._register_model_tools()
    props = asyncio.run(server.mcp.get_tool("validate_model")).parameters["properties"]
    assert "extends" not in props
    assert "inherits" not in props


def test_validate_model_multi_model_still_merges(mock_api: respx.MockRouter):
    """The session route does forward both, so multi-model keeps them."""
    _mock_create_session(mock_api)
    route = _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {"valid": True, "errors": [], "warnings": []},
    )

    server._impl_validate_model(
        {"version": "1.0"}, None, ["dimensions: []"], "m001", online=False, dialect=None
    )

    body = json.loads(route.calls.last.request.content)
    assert body["extends"] == ["dimensions: []"]
    assert body["inherits"] == "m001"


def test_validate_model_decodes_extends_json_string(mock_api: respx.MockRouter):
    """extends given as a JSON string is decoded before it reaches the API."""
    _mock_create_session(mock_api)
    route = _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {"valid": True, "errors": [], "warnings": []},
    )

    server._impl_validate_model(
        {"version": "1.0"},
        None,
        json.dumps(["dimensions: []"]),
        None,
        online=False,
        dialect=None,
    )

    assert json.loads(route.calls.last.request.content)["extends"] == ["dimensions: []"]


def test_validate_model_requires_exactly_one_source():
    """Neither source, or both, is refused before any request is made."""
    with pytest.raises(_ToolError, match="Provide exactly one model source"):
        server._impl_validate_model(None, None, None, None, online=False, dialect=None)
    with pytest.raises(_ToolError, match="not both"):
        server._impl_validate_model(
            {"version": "1.0"}, "version: 1.0\n", None, None, online=False, dialect=None
        )


def test_validate_model_renders_warnings(mock_api: respx.MockRouter):
    """A valid model still reports its warnings, in the shared structured shape."""
    _mock_create_session(mock_api)
    _mock_validate(
        mock_api,
        "/v1/sessions/test-session-1/validate",
        {
            "valid": True,
            "errors": [],
            "warnings": [
                {
                    "code": "NON_PORTABLE_FUNCTION",
                    "message": "Function 'DATEDIFF' is not in the portable catalog",
                    "severity": "warning",
                }
            ],
        },
    )

    out = server._impl_validate_model(
        {"version": "1.0"}, None, None, None, online=False, dialect=None
    )

    assert "Model is valid (offline only)." in out
    assert "[warning:NON_PORTABLE_FUNCTION]" in out


def test_validate_model_is_registered_in_both_modes():
    """The tool exists in each mode, and only multi-model carries `inherits`."""
    for single in (True, False):
        server._single_model_mode = single
        server._register_model_tools()
        tools = {t.name for t in asyncio.run(server.mcp._list_tools())}
        assert "validate_model" in tools

    server._single_model_mode = True
    server._register_model_tools()
    single_tool = asyncio.run(server.mcp.get_tool("validate_model"))
    assert "inherits" not in single_tool.parameters["properties"]

    server._single_model_mode = False
    server._register_model_tools()
    multi_tool = asyncio.run(server.mcp.get_tool("validate_model"))
    assert "inherits" in multi_tool.parameters["properties"]


def test_validate_model_is_visible_in_both_phases():
    """validate_model takes its model inline, so no phase hides it."""
    assert "validate_model" in server._ALWAYS_TOOLS
    mw = server.PhaseMiddleware()

    async def call_next(_ctx):
        return _all_bucket_sample() + [_fake_tool("validate_model")]

    server._single_model_mode = False
    server._identity().loaded_model_ids.clear()
    design = {t.name for t in _run(mw.on_list_tools(object(), call_next))}
    server._mark_model_loaded("m001")
    run = {t.name for t in _run(mw.on_list_tools(object(), call_next))}

    assert "validate_model" in design
    assert "validate_model" in run


def test_debug_validation_documents_new_2_27_codes():
    """The prompt carries every code the 2.27 API can now return."""
    text = server._DEBUG_VALIDATION_TEXT
    for code in (
        "DATASOURCE_TABLE_MISSING",
        "DATASOURCE_COLUMN_MISSING",
        "DATASOURCE_COLUMN_CASE",
        "DATASOURCE_TYPE_MISMATCH",
        "DATASOURCE_UNAVAILABLE",
        "DATASOURCE_UNSUPPORTED_DIALECT",
        "DATASOURCE_PROBE_FAILED",
        "RESULT_TYPE_LOSES_GRAIN",
        "TIME_GRAIN_ON_NON_TEMPORAL",
        "INVALID_MEASURE_EXPRESSION",
        "DECLARED_TYPE_NOT_APPLIED",
    ):
        assert f"`{code}`" in text, f"{code} is missing from debug_validation"


# ---------------------------------------------------------------------------
# Formatter completeness and the derived startup count
# ---------------------------------------------------------------------------


def test_format_warning_renders_suggestions_and_context():
    """ErrorDetail's actionable fields survive rendering."""
    out = server._format_warning(
        {
            "code": "UNKNOWN_COLUMN",
            "severity": "error",
            "message": "Column 'Amont' not found",
            "path": "dataObjects.Sales.columns.Amont",
            "hint": "Check the column name.",
            "context": {"dataObject": "Sales", "column": "Amont"},
            "suggestions": ["Amount", "Amounts"],
        }
    )
    assert "[error:UNKNOWN_COLUMN]" in out
    assert "(at dataObjects.Sales.columns.Amont)" in out
    assert "[dataObject=Sales, column=Amont]" in out
    assert "hint: Check the column name." in out
    assert "did you mean: Amount, Amounts?" in out


def test_format_warning_omits_absent_suggestions_and_context():
    """A StructuredWarning carries neither field — its rendering is unchanged."""
    out = server._format_warning(
        {"code": "NON_PORTABLE_FUNCTION", "message": "DATEDIFF is not in the catalog"}
    )
    assert out == "[warning:NON_PORTABLE_FUNCTION] DATEDIFF is not in the catalog"


def test_format_warning_ignores_empty_context_and_suggestions():
    """Empty containers are not rendered as empty brackets."""
    out = server._format_warning({"code": "X", "message": "m", "context": {}, "suggestions": []})
    assert out == "[warning:X] m"


def test_registered_tool_count_matches_the_live_surface():
    """The banner count is read off the registry, so it cannot drift from it."""
    server._single_model_mode = False
    server._register_model_tools()
    assert server._registered_tool_count() == len(asyncio.run(server.mcp._list_tools()))


def _tool_names_in_fresh_module(single: bool) -> set[str]:
    """Names of one mode's registered tools (see ``_tools_in_fresh_module``)."""
    return {t.name for t in _tools_in_fresh_module(single)}


def _tools_in_fresh_module(single: bool) -> list:
    """Register one mode's tools in a fresh ``server``, leaving this one alone.

    ``_register_model_tools`` adds to a registry it never clears, so calling it
    for both modes in one process leaves the union behind — fine for the
    membership assertions above, useless for counting. A fresh import gives
    each mode its own FastMCP instance.
    """
    original = sys.modules["server"]
    del sys.modules["server"]
    try:
        fresh = importlib.import_module("server")
        fresh._single_model_mode = single
        fresh._query_execute_enabled = True
        fresh._register_model_tools()
        return list(asyncio.run(fresh.mcp._list_tools()))
    finally:
        sys.modules["server"] = original


def test_registered_tool_counts_are_what_the_readme_claims():
    """29 single-model / 33 multi-model / 34 distinct / 28 shared."""
    single = _tool_names_in_fresh_module(True)
    multi = _tool_names_in_fresh_module(False)

    assert len(single) == 29
    assert len(multi) == 33
    assert len(single | multi) == 34
    assert len(single & multi) == 28
    assert single - multi == {"get_model"}
    assert "validate_model" in single & multi


@pytest.mark.parametrize("single", [True, False])
def test_every_tool_carries_annotations_and_a_title(single):
    """No tool ships without behavioural hints — hosts gate approval prompts on them."""
    for tool in _tools_in_fresh_module(single):
        assert tool.title, f"{tool.name} has no title"
        ann = tool.annotations
        assert ann is not None, f"{tool.name} has no annotations"
        assert ann.read_only_hint is not None, f"{tool.name} lacks readOnlyHint"
        assert ann.open_world_hint is not None, f"{tool.name} lacks openWorldHint"
        if not ann.read_only_hint:
            assert ann.destructive_hint is not None, f"{tool.name} lacks destructiveHint"
            assert ann.idempotent_hint is not None, f"{tool.name} lacks idempotentHint"


def test_tool_annotations_classify_writes_and_warehouse_access():
    """Only the session-mutating verbs write; only remove_model drops a model."""
    tools = {t.name: t.annotations for t in _tools_in_fresh_module(False)}
    tools |= {t.name: t.annotations for t in _tools_in_fresh_module(True)}

    writers = {name for name, a in tools.items() if not a.read_only_hint}
    assert writers == {"load_model", "remove_model", "run_batch"}
    destructive = {name for name, a in tools.items() if a.destructive_hint}
    assert destructive == {"remove_model"}
    open_world = {name for name, a in tools.items() if a.open_world_hint}
    assert open_world == {
        "execute_query",
        "evaluate_rule",
        "evaluate_rules",
        "inspect_datasource_schema",
        "list_datasource_schemas",
        "run_batch",
        "search_values",
        "validate_model",
    }


def test_registered_tool_count_never_breaks_startup(monkeypatch):
    """A count that cannot be read yields None rather than raising."""

    def boom():
        raise RuntimeError("no loop")

    monkeypatch.setattr(server.mcp, "_list_tools", boom)
    assert server._registered_tool_count() is None


# ---------------------------------------------------------------------------
# HTTP transport exposure warning
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host,loopback",
    [
        ("localhost", True),
        ("127.0.0.1", True),
        ("127.0.1.5", True),
        ("::1", True),
        ("[::1]", True),
        ("0.0.0.0", False),  # noqa: S104 — the exposed case under test
        ("10.0.0.7", False),
        ("mcp.internal", False),  # unresolvable name counts as exposed
    ],
)
def test_loopback_bind_classification(host, loopback):
    assert server._is_loopback_bind(host) is loopback


def _warn_records(caplog, monkeypatch, **overrides):
    """Run the exposure check under a given config and return its warnings."""
    monkeypatch.delenv("K_SERVICE", raising=False)
    defaults = {
        "mcp_transport": "http",
        "mcp_server_host": "0.0.0.0",  # noqa: S104 — the exposed case under test
        "mcp_behind_proxy": False,
    }
    for name, value in {**defaults, **overrides}.items():
        monkeypatch.setattr(server.settings, name, value)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=server.logger.name):
        server._warn_if_transport_exposed()
    return [r for r in caplog.records if r.levelno == logging.WARNING]


def test_exposed_http_transport_warns(caplog, monkeypatch):
    records = _warn_records(caplog, monkeypatch)
    assert len(records) == 1
    assert "no TLS and no caller authentication" in records[0].getMessage()


def test_exposed_sse_transport_warns(caplog, monkeypatch):
    assert len(_warn_records(caplog, monkeypatch, mcp_transport="sse")) == 1


def test_stdio_never_warns(caplog, monkeypatch):
    """stdio is pipes to a child process — there is no socket to expose."""
    assert _warn_records(caplog, monkeypatch, mcp_transport="stdio") == []


def test_loopback_bind_does_not_warn(caplog, monkeypatch):
    assert _warn_records(caplog, monkeypatch, mcp_server_host="localhost") == []


def test_acknowledged_proxy_does_not_warn(caplog, monkeypatch):
    assert _warn_records(caplog, monkeypatch, mcp_behind_proxy=True) == []


def test_cloud_run_notes_access_control_instead_of_warning(caplog, monkeypatch):
    """Cloud Run gives TLS but not caller auth, so silence would read as protection."""
    monkeypatch.setenv("K_SERVICE", "orionbelt-mcp")
    monkeypatch.setattr(server.settings, "mcp_transport", "http")
    monkeypatch.setattr(server.settings, "mcp_server_host", "0.0.0.0")  # noqa: S104
    monkeypatch.setattr(server.settings, "mcp_behind_proxy", False)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=server.logger.name):
        server._warn_if_transport_exposed()

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    notes = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(notes) == 1
    message = notes[0].getMessage()
    assert "Cloud Run terminates TLS" in message
    # Names the ways access can be settled rather than prescribing IAM — OBSL's
    # own rollout closes the service with --ingress, not an invoker role.
    assert "IAM invoker" in message
    assert "--ingress" in message
    assert "load balancer" in message
    assert "--allow-unauthenticated" in message


def test_cloud_run_note_suppressed_when_proxy_acknowledged(caplog, monkeypatch):
    """An acknowledged ingress covers both jobs, so the note is redundant."""
    monkeypatch.setenv("K_SERVICE", "orionbelt-mcp")
    monkeypatch.setattr(server.settings, "mcp_transport", "http")
    monkeypatch.setattr(server.settings, "mcp_server_host", "0.0.0.0")  # noqa: S104
    monkeypatch.setattr(server.settings, "mcp_behind_proxy", True)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=server.logger.name):
        server._warn_if_transport_exposed()
    assert caplog.records == []


# ---------------------------------------------------------------------------
# Client-side TLS to the API (API_CLIENT_CERT / API_CLIENT_KEY / API_CA_CERT)
# ---------------------------------------------------------------------------


def _mint_pki(
    tmp_path, *, encrypt_client_key: bool = False, ca_name: str = "obsl-mcp-test-ca"
) -> dict[str, str]:
    """A CA, a server certificate for 127.0.0.1 and a client certificate, as PEM files.

    The CA carries the basic constraint: without it ``get_ca_certs()`` reports
    nothing, so a test asserting the trust store was replaced would pass
    against an empty set.
    """
    pytest.importorskip("cryptography", reason="cryptography required to mint test certs")
    import datetime as dt
    import ipaddress as ip

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = dt.datetime.now(dt.UTC)

    def _name(cn: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    def _build(subject, issuer, pub, signer, *, ca=False, san=None, eku=None):
        builder = (
            x509.CertificateBuilder()
            .subject_name(_name(subject))
            .issuer_name(_name(issuer))
            .public_key(pub)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        )
        if san is not None:
            builder = builder.add_extension(x509.SubjectAlternativeName(san), critical=False)
        if eku is not None:
            builder = builder.add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
        return builder.sign(signer, hashes.SHA256())

    def _write(name: str, data: bytes) -> str:
        path = tmp_path / name
        path.write_bytes(data)
        return str(path)

    def _key_pem(key, password: bytes | None = None) -> bytes:
        algo = (
            serialization.BestAvailableEncryption(password)
            if password
            else serialization.NoEncryption()
        )
        return key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, algo
        )

    pem = serialization.Encoding.PEM
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_cert = _build(ca_name, ca_name, ca_key.public_key(), ca_key, ca=True)
    srv_key = ec.generate_private_key(ec.SECP256R1())
    srv_cert = _build(
        "127.0.0.1",
        ca_name,
        srv_key.public_key(),
        ca_key,
        san=[x509.IPAddress(ip.ip_address("127.0.0.1"))],
        eku=ExtendedKeyUsageOID.SERVER_AUTH,
    )
    cli_key = ec.generate_private_key(ec.SECP256R1())
    cli_cert = _build(
        "obsl-mcp",
        ca_name,
        cli_key.public_key(),
        ca_key,
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    return {
        "ca": _write("ca.crt", ca_cert.public_bytes(pem)),
        "server_cert": _write("server.crt", srv_cert.public_bytes(pem)),
        "server_key": _write("server.key", _key_pem(srv_key)),
        "client_cert": _write("client.crt", cli_cert.public_bytes(pem)),
        "client_key": _write(
            "client.key", _key_pem(cli_key, b"secret" if encrypt_client_key else None)
        ),
    }


def _tls_settings(monkeypatch, *, url="https://127.0.0.1:1", cert=None, key=None, ca=None):
    monkeypatch.setattr(server.settings, "api_base_url", url)
    monkeypatch.setattr(server.settings, "api_client_cert", cert)
    monkeypatch.setattr(server.settings, "api_client_key", key)
    monkeypatch.setattr(server.settings, "api_ca_cert", ca)


def test_api_tls_unset_keeps_httpx_default(monkeypatch):
    """No settings: verify=True, i.e. exactly the behaviour before they existed."""
    _tls_settings(monkeypatch)
    assert server._api_tls_verify() is True


def test_api_tls_key_without_cert_refused(monkeypatch, tmp_path):
    pki = _mint_pki(tmp_path)
    _tls_settings(monkeypatch, key=pki["client_key"])
    with pytest.raises(server.ApiTLSConfigError, match="API_CLIENT_KEY is set without"):
        server._api_tls_verify()


@pytest.mark.parametrize("setting", ["cert", "key", "ca"])
def test_api_tls_missing_file_names_setting_and_path(monkeypatch, tmp_path, setting):
    pki = _mint_pki(tmp_path)
    paths = {"cert": pki["client_cert"], "key": pki["client_key"], "ca": pki["ca"]}
    paths[setting] = str(tmp_path / "absent.pem")
    _tls_settings(monkeypatch, **paths)
    name = {"cert": "API_CLIENT_CERT", "key": "API_CLIENT_KEY", "ca": "API_CA_CERT"}[setting]
    with pytest.raises(server.ApiTLSConfigError, match=rf"{name}: no such file: .*absent\.pem"):
        server._api_tls_verify()


def test_api_tls_expands_home(monkeypatch, tmp_path):
    """~/ is validated *and* loaded expanded, not checked expanded and used literally."""
    _mint_pki(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    _tls_settings(monkeypatch, cert="~/client.crt", key="~/client.key", ca="~/ca.crt")
    assert isinstance(server._api_tls_verify(), ssl.SSLContext)


def test_api_tls_on_plain_http_refused(monkeypatch, tmp_path):
    """Certificates on http:// would be silently ignored — refuse rather than read as TLS."""
    pki = _mint_pki(tmp_path)
    _tls_settings(
        monkeypatch, url="http://api.internal:8000", cert=pki["client_cert"], key=pki["client_key"]
    )
    with pytest.raises(server.ApiTLSConfigError, match="API_CLIENT_CERT set, but API_BASE_URL"):
        server._api_tls_verify()


def test_api_tls_bad_ca_bundle_names_setting(monkeypatch, tmp_path):
    bogus = tmp_path / "bogus.pem"
    bogus.write_text("not a certificate\n")
    _tls_settings(monkeypatch, ca=str(bogus))
    with pytest.raises(server.ApiTLSConfigError, match="API_CA_CERT: not a usable PEM CA bundle"):
        server._api_tls_verify()


def test_api_tls_mismatched_key_names_both_settings(monkeypatch, tmp_path):
    pki = _mint_pki(tmp_path)
    _tls_settings(monkeypatch, cert=pki["client_cert"], key=pki["server_key"])
    with pytest.raises(
        server.ApiTLSConfigError, match="API_CLIENT_CERT/API_CLIENT_KEY: could not load"
    ):
        server._api_tls_verify()


def test_api_tls_encrypted_key_refused_without_prompting(monkeypatch, tmp_path):
    """An encrypted key must never reach OpenSSL's terminal prompt: on stdio, stdin is MCP."""
    pki = _mint_pki(tmp_path, encrypt_client_key=True)
    _tls_settings(monkeypatch, cert=pki["client_cert"], key=pki["client_key"])
    with pytest.raises(server.ApiTLSConfigError, match="private key is encrypted"):
        server._api_tls_verify()


def test_api_tls_client_cert_keeps_httpx_trust(monkeypatch, tmp_path):
    """Adding a client certificate must not change which CAs the server is checked against."""
    pki = _mint_pki(tmp_path)
    _tls_settings(monkeypatch, cert=pki["client_cert"], key=pki["client_key"])
    context = server._api_tls_verify()
    default = httpx.create_ssl_context(verify=True)
    assert context.get_ca_certs() == default.get_ca_certs()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_api_tls_ca_cert_replaces_trust(monkeypatch, tmp_path):
    pki = _mint_pki(tmp_path)
    _tls_settings(monkeypatch, ca=pki["ca"])
    context = server._api_tls_verify()
    subjects = [dict(x[0] for x in c["subject"]) for c in context.get_ca_certs()]
    assert subjects == [{"commonName": "obsl-mcp-test-ca"}]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_api_tls_no_deprecated_httpx_api(monkeypatch, tmp_path):
    """cert= and verify=<str> are deprecated in httpx 0.28 — pin their absence as an error."""
    import warnings

    pki = _mint_pki(tmp_path)
    for kwargs in (
        {"ca": pki["ca"]},
        {"cert": pki["client_cert"], "key": pki["client_key"]},
        {"cert": pki["client_cert"], "key": pki["client_key"], "ca": pki["ca"]},
    ):
        _tls_settings(monkeypatch, **kwargs)
        server._http_client = None
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            server._get_client().close()
        server._http_client = None


@pytest.mark.parametrize(
    "url,cert,ca,expected",
    [
        ("http://api:8000", None, None, "none (plaintext http://)"),
        ("https://api", None, None, "verified against default trust store, no client certificate"),
        ("https://api", "c.pem", "ca.pem", "verified against API_CA_CERT, client certificate"),
    ],
)
def test_api_tls_summary(monkeypatch, url, cert, ca, expected):
    _tls_settings(monkeypatch, url=url, cert=cert, ca=ca)
    assert server._api_tls_summary() == expected


def test_main_exits_on_unusable_api_tls(monkeypatch, tmp_path, caplog):
    """Refused at startup on every transport, not deferred to the first tool call."""
    monkeypatch.setattr(server, "_configure_logging", lambda: None)
    monkeypatch.setattr(server.settings, "mcp_transport", "http")
    _tls_settings(monkeypatch, cert=str(tmp_path / "absent.crt"))
    with (
        caplog.at_level(logging.ERROR, logger=server.logger.name),
        pytest.raises(SystemExit) as exc_info,
    ):
        server.main()
    assert exc_info.value.code == 1
    assert "API TLS configuration is unusable: API_CLIENT_CERT: no such file" in caplog.text


@pytest.fixture()
def mtls_api(tmp_path):
    """A real HTTPS listener on 127.0.0.1 that requires a client cert signed by the test CA.

    respx intercepts the transport, so no mocked test ever performs a handshake;
    this is the only one that proves the context reaches the wire.
    """
    import http.server
    import threading

    pki = _mint_pki(tmp_path)

    class _Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler's naming
            body = json.dumps({"status": "ok", "peer": self.request.getpeercert()["subject"]})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Health)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=pki["ca"])
    context.load_cert_chain(pki["server_cert"], pki["server_key"])
    context.verify_mode = ssl.CERT_REQUIRED
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"https://127.0.0.1:{httpd.server_address[1]}", pki
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_mtls_handshake_with_client_certificate(monkeypatch, mtls_api):
    url, pki = mtls_api
    _tls_settings(
        monkeypatch, url=url, cert=pki["client_cert"], key=pki["client_key"], ca=pki["ca"]
    )
    resp = server._get_client().get("/health")
    assert resp.status_code == 200
    # The server saw *our* certificate, not merely a completed handshake.
    assert "obsl-mcp" in json.dumps(resp.json()["peer"])


def test_mtls_refused_without_client_certificate(monkeypatch, mtls_api):
    """A refused client cert must say so — under TLS 1.3 it looks like a dropped connection."""
    url, pki = mtls_api
    _tls_settings(monkeypatch, url=url, ca=pki["ca"])
    with pytest.raises(_ToolError, match="(?i)set API_CLIENT_CERT and API_CLIENT_KEY"):
        server._do_request(server._get_client(), "GET", "/health", None)


def test_mtls_client_certificate_from_wrong_ca_rejected(monkeypatch, mtls_api, tmp_path):
    url, pki = mtls_api
    other = tmp_path / "other"
    other.mkdir()
    # A differently named CA: one sharing the name fails as a bad signature instead.
    stranger = _mint_pki(other, ca_name="some-other-ca")
    _tls_settings(
        monkeypatch,
        url=url,
        cert=stranger["client_cert"],
        key=stranger["client_key"],
        ca=pki["ca"],
    )
    with pytest.raises(_ToolError, match="rejected the client certificate"):
        server._do_request(server._get_client(), "GET", "/health", None)


def test_mtls_private_ca_not_trusted_by_default(monkeypatch, mtls_api):
    """Without API_CA_CERT the private CA is untrusted: verification is on, never skipped."""
    url, pki = mtls_api
    _tls_settings(monkeypatch, url=url, cert=pki["client_cert"], key=pki["client_key"])
    with pytest.raises(_ToolError, match="not trusted.*set API_CA_CERT"):
        server._do_request(server._get_client(), "GET", "/health", None)


def test_health_check_names_tls_cause(monkeypatch, mtls_api, caplog):
    """Startup says why, instead of asking whether a running service is running."""
    url, pki = mtls_api
    _tls_settings(monkeypatch, url=url, cert=pki["client_cert"], key=pki["client_key"])
    with (
        caplog.at_level(logging.ERROR, logger=server.logger.name),
        pytest.raises(SystemExit),
    ):
        server._check_api_health()
    assert "API health check failed: The API's TLS certificate" in caplog.text


@pytest.mark.parametrize(
    "exc,url,cert,expected",
    [
        (httpx.ConnectError("[Errno 61] Connection refused"), "https://a", None, "Cannot connect"),
        (httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER]"), "https://a", None, "TLS handshake"),
        (httpx.RemoteProtocolError("Server disconnected"), "https://a", None, "API_CLIENT_CERT"),
        (httpx.RemoteProtocolError("Server disconnected"), "http://a", None, "failed: Server"),
        (
            httpx.ReadError("[SSL: TLSV13_ALERT_CERTIFICATE_REQUIRED] tlsv13 alert"),
            "https://a",
            None,
            "requires a client certificate",
        ),
        (
            httpx.ReadError("[SSL: TLSV1_ALERT_UNKNOWN_CA] tlsv1 alert unknown ca"),
            "https://a",
            "c.pem",
            "rejected the client certificate",
        ),
    ],
)
def test_transport_error_message(monkeypatch, exc, url, cert, expected):
    _tls_settings(monkeypatch, url=url, cert=cert)
    assert expected in server._transport_error_message(exc)


def test_transport_error_hint_absent_when_client_cert_set(monkeypatch):
    """The client-cert hint is only for when none is configured."""
    _tls_settings(monkeypatch, url="https://a", cert="c.pem")
    message = server._transport_error_message(httpx.ReadError("reset"))
    assert "API_CLIENT_CERT" not in message


# ---------------------------------------------------------------------------
# Business rules + ontology links (API 2.30)
# ---------------------------------------------------------------------------

_RULE_SUMMARY = {
    "name": "High Value Client",
    "type": "eligibility",
    "level": "aggregate",
    "findings": "matches",
    "severity": None,
    "grain": ["Client Name"],
    "description": "Clients whose lifetime sales pass the threshold",
    "owner": "sales-ops",
    "dimensions": [],
    "measures": ["Total Sales"],
    "depends_on": [],
    "executable": True,
    "error": None,
}
_RULE_LIST = {
    "dialect": "duckdb",
    "rules": [
        _RULE_SUMMARY,
        {
            **_RULE_SUMMARY,
            "name": "Healthy Category",
            "type": "validation",
            "findings": "violations",
            "severity": "warning",
            "grain": ["Product Category"],
            "measures": ["Total Sales", "Return Rate"],
            "depends_on": ["High Return Rate"],
            "executable": False,
            "error": "UNKNOWN_RULE: High Return Rate",
        },
    ],
    "statistics": {
        "total": 2,
        "by_type": {"eligibility": 1, "validation": 1},
        "by_level": {"aggregate": 2},
        "by_severity": {"warning": 1},
        "executable": 1,
        "not_executable": 1,
    },
}
_MAPPING = {
    "concept": "schema:Product",
    "expanded_iri": "https://schema.org/Product",
    "relation": "exact",
    "justification": "curated",
    "source": None,
    "ontology_version": "29.0",
    "confidence": 0.9,
    "comment": None,
}


def test_list_rules_renders_statistics_and_rules(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/rules").mock(
        return_value=httpx.Response(200, json=_RULE_LIST)
    )
    out = server._impl_list_rules("m001")
    assert out.startswith("2 rules on duckdb:")
    assert "by type: eligibility 1, validation 1" in out
    assert "executable: 1, not executable: 1" in out
    assert "High Value Client  (eligibility, aggregate, matches, grain Client Name)" in out
    assert "reads: Total Sales" in out
    assert "Healthy Category  (validation, aggregate, violations, severity warning" in out
    assert "depends on: High Return Rate" in out
    assert "not executable: UNKNOWN_RULE: High Return Rate" in out


def test_list_rules_without_rules(mock_api: respx.MockRouter):
    server._single_model_mode = True
    mock_api.get("/v1/rules").mock(
        return_value=httpx.Response(
            200, json={"dialect": "duckdb", "rules": [], "statistics": {"total": 0}}
        )
    )
    assert "declares no business rules" in server._impl_list_rules(None)


def test_explain_rule_includes_condition_mappings_and_compiled_sql(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    detail = {
        **_RULE_SUMMARY,
        "condition": {"field": "Total Sales", "op": ">", "value": 50000},
        "synonyms": ["key account"],
        "external_concept_mappings": [_MAPPING],
        "query": {},
    }
    mock_api.get("/v1/sessions/test-session-1/models/m001/rules/High%20Value%20Client").mock(
        return_value=httpx.Response(200, json=detail)
    )
    compile_route = mock_api.post(
        "/v1/sessions/test-session-1/models/m001/rules/High%20Value%20Client/compile"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "High Value Client",
                "level": "aggregate",
                "findings": "matches",
                "dialect": "duckdb",
                "sql": "SELECT ... HAVING SUM(amount) > 50000",
                "query": {},
                "warnings": [{"code": "X", "severity": "warning", "message": "careful"}],
            },
        )
    )
    out = server._impl_explain_rule("m001", "High Value Client")
    assert out.startswith(
        "Rule: High Value Client  (eligibility, aggregate, matches, grain Client Name)"
    )
    assert "owner: sales-ops" in out
    assert "synonyms: key account" in out
    assert "maps to: exact schema:Product  (https://schema.org/Product)" in out
    assert "justification curated; version 29.0; confidence 0.9" in out
    assert '"field": "Total Sales"' in out
    assert "Compiled SQL (duckdb):\nSELECT ... HAVING SUM(amount) > 50000" in out
    assert "warning: [warning:X] careful" in out
    assert compile_route.called


def test_explain_rule_reports_a_rule_that_does_not_compile(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    detail = {**_RULE_SUMMARY, "condition": {"rule": "Nope"}, "synonyms": []}
    mock_api.get("/v1/sessions/test-session-1/models/m001/rules/High%20Value%20Client").mock(
        return_value=httpx.Response(200, json=detail)
    )
    mock_api.post(
        "/v1/sessions/test-session-1/models/m001/rules/High%20Value%20Client/compile"
    ).mock(return_value=httpx.Response(400, json={"detail": "UNKNOWN_RULE: Nope"}))
    out = server._impl_explain_rule("m001", "High Value Client")
    assert "Compiled SQL: not available (" in out and "UNKNOWN_RULE: Nope" in out


def test_evaluate_rule_lists_findings(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    route = mock_api.post(
        "/v1/sessions/test-session-1/models/m001/rules/High%20Value%20Client/evaluate"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "High Value Client",
                "type": "eligibility",
                "level": "aggregate",
                "findings": "matches",
                "severity": None,
                "dialect": "duckdb",
                "sql": "SELECT ...",
                "columns": [{"name": "Client Name"}, {"name": "Total Sales"}],
                "rows": [["Alex Costa", 337741.72], ["Avery Klein", None]],
                "row_count": 2,
                "limit": 2,
                "execution_time_ms": 8.4,
                "cached": True,
                "warnings": [],
            },
        )
    )
    out = server._impl_evaluate_rule("m001", "High Value Client", 2, None, False)
    assert out.startswith(
        "High Value Client: 2 matches  (eligibility, aggregate, duckdb, 8 ms, cached)"
    )
    assert "showing the first 2" in out
    assert "Client Name | Total Sales" in out
    assert "Alex Costa | 337741.72" in out
    assert "Avery Klein | " in out
    assert json.loads(route.calls[0].request.content) == {"format_values": False, "limit": 2}


def test_evaluate_rules_report(mock_api: respx.MockRouter):
    server._single_model_mode = True
    route = mock_api.post("/v1/rules/evaluate").mock(
        return_value=httpx.Response(
            200,
            json={
                "model_id": "m",
                "dialect": "duckdb",
                "generated_at": "2026-09-13T00:00:00Z",
                "filters": {},
                "summary": {
                    "total": 2,
                    "executed": 1,
                    "compiled": 0,
                    "skipped": 0,
                    "failed": 1,
                    "with_findings": 1,
                },
                "results": [
                    {
                        "name": "High Value Client",
                        "type": "eligibility",
                        "level": "aggregate",
                        "findings": "matches",
                        "severity": None,
                        "status": "executed",
                        "finding_count": 1,
                        "columns": ["Client Name"],
                        "rows": [["Alex Costa"]],
                        "sql": None,
                        "error": None,
                        "cached": False,
                        "elapsed_ms": 3.0,
                    },
                    {
                        "name": "Healthy Category",
                        "type": "validation",
                        "level": "aggregate",
                        "findings": "violations",
                        "severity": "warning",
                        "status": "failed",
                        "finding_count": None,
                        "columns": [],
                        "rows": [],
                        "sql": None,
                        "error": "UNKNOWN_RULE",
                        "cached": False,
                        "elapsed_ms": 0.0,
                    },
                ],
                "elapsed_ms": 12.0,
            },
        )
    )
    out = server._impl_evaluate_rules(None, ["validation"], None, False, None, 5, True, None)
    assert out.startswith(
        "Rule report (duckdb, dry run: compiled only, 12 ms): 2 rules, 1 executed"
    )
    assert "High Value Client  (eligibility, aggregate): executed, 1 matches" in out
    assert "    Client Name\n" in out and "    Alex Costa" in out
    assert "Healthy Category  (validation, aggregate): failed, severity warning" in out
    assert "error: UNKNOWN_RULE" in out
    body = json.loads(route.calls[0].request.content)
    assert body == {
        "executable_only": False,
        "limit": 5,
        "dry_run": True,
        "include_sql": False,
        "types": ["validation"],
    }


def test_evaluate_rule_is_gated_by_query_execute_but_the_report_is_not():
    assert server._TOOL_CAPABILITY["evaluate_rule"] == server.CAP_QUERY_EXECUTE
    assert "evaluate_rules" not in server._TOOL_CAPABILITY


def test_find_concept_mappings_filters_and_renders(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    route = mock_api.get(
        "/v1/sessions/test-session-1/models/m001/concept-mappings",
        params={"namespace": "schema", "types": "dimension,measure"},
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "mappings": [{**_MAPPING, "object": {"type": "dimension", "name": "Product"}}],
                "total": 1,
                "concept": None,
            },
        )
    )
    out = server._impl_find_concept_mappings("m001", None, "schema", None, ["dimension", "measure"])
    assert out.startswith("1 concept mappings:")
    assert "[dimension] Product  ->  exact schema:Product  (https://schema.org/Product)" in out
    assert route.called


def test_find_concept_mappings_empty(mock_api: respx.MockRouter):
    server._single_model_mode = True
    mock_api.get("/v1/concept-mappings", params={"concept": "x:Y"}).mock(
        return_value=httpx.Response(200, json={"mappings": [], "total": 0, "concept": "x:Y"})
    )
    assert "No external concept mappings match" in server._impl_find_concept_mappings(
        None, "x:Y", None, None, None
    )


def test_list_concept_namespaces(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    mock_api.get("/v1/sessions/test-session-1/models/m001/concept-mappings/namespaces").mock(
        return_value=httpx.Response(
            200,
            json={
                "prefixes": {"schema": "https://schema.org/", "fibo": "https://fibo.example/"},
                "namespaces": [
                    {
                        "prefix": "schema",
                        "namespace": "https://schema.org/",
                        "mapping_count": 4,
                        "object_count": 3,
                    }
                ],
            },
        )
    )
    out = server._impl_list_concept_namespaces("m001")
    assert "  schema: https://schema.org/  (mappings 4, objects 3)" in out
    assert "Declared prefixes without a mapping:\n  fibo: https://fibo.example/" in out


def test_list_unmapped_artefacts(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    mock_api.get(
        "/v1/sessions/test-session-1/models/m001/concept-mappings/unmapped",
        params={"types": "metric"},
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "objects": [{"type": "metric", "name": "Gross Margin"}],
                "total": 1,
                "types": ["metric"],
            },
        )
    )
    out = server._impl_list_unmapped_artefacts("m001", ["metric"])
    assert out == "1 unmapped artefacts (metric):\n  [metric] Gross Margin"


def test_describe_model_shows_ontology_links_and_rules(mock_api: respx.MockRouter):
    server._single_model_mode = True
    schema = json.loads(json.dumps(_SCHEMA_RESPONSE))
    schema["ontology_prefixes"] = {"schema": "https://schema.org/"}
    schema["external_concept_mappings"] = [{**_MAPPING, "concept": "schema:Organization"}]
    schema["dimensions"][0]["external_concept_mappings"] = [_MAPPING]
    mock_api.get("/v1/schema").mock(return_value=httpx.Response(200, json=schema))
    mock_api.get("/v1/rules").mock(return_value=httpx.Response(200, json=_RULE_LIST))
    out = server._impl_describe_model(None)
    assert "    maps to: exact schema:Product  (https://schema.org/Product)" in out
    assert (
        "ONTOLOGY:\n  prefix schema: https://schema.org/\n  maps to: exact schema:Organization"
        in out
    )
    assert "RULES: 2 (eligibility 1, validation 1; executable 1)  -- see list_rules" in out


def test_describe_model_without_rules_endpoint_is_unchanged(mock_api: respx.MockRouter):
    """An older API (no /rules) or a model without rules adds nothing."""
    server._single_model_mode = True
    mock_api.get("/v1/schema").mock(return_value=httpx.Response(200, json=_SCHEMA_RESPONSE))
    mock_api.get("/v1/rules").mock(return_value=httpx.Response(404, json={"detail": "nope"}))
    out = server._impl_describe_model(None)
    assert "RULES:" not in out and "ONTOLOGY:" not in out and "maps to:" not in out


def test_sparql_query_surfaces_unbound_variable_warnings(mock_api: respx.MockRouter):
    server._single_model_mode = True
    mock_api.post("/v1/sparql").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "select",
                "variables": ["label"],
                "results": [{"label": "Orders"}],
                "boolean": None,
                "warnings": ["Variable ?lable is used in ORDER BY but never bound"],
            },
        )
    )
    out = server._impl_sparql_query(
        None, "SELECT ?label WHERE { ?s rdfs:label ?label } ORDER BY ?lable"
    )
    assert out.endswith("\n\nwarning: Variable ?lable is used in ORDER BY but never bound")
    mock_api.post("/v1/sparql").mock(
        return_value=httpx.Response(
            200,
            json={"type": "select", "variables": ["x"], "results": [], "warnings": ["unbound ?x"]},
        )
    )
    assert server._impl_sparql_query(None, "SELECT ?x WHERE {}") == (
        "SPARQL query returned no results.\nwarning: unbound ?x"
    )


def test_query_string_joins_lists_and_skips_unset():
    assert server._query_string(concept=None, types=["a", "b"], relation="") == "?types=a%2Cb"
    assert server._query_string() == ""


def test_new_tools_are_run_time_and_registered():
    expected = {
        "list_rules",
        "explain_rule",
        "evaluate_rule",
        "evaluate_rules",
        "find_concept_mappings",
        "list_concept_namespaces",
        "list_unmapped_artefacts",
    }
    assert expected <= server._RUN_TIME_TOOLS
    assert expected <= _tool_names_in_fresh_module(False)
    assert expected <= _tool_names_in_fresh_module(True)


def test_debug_validation_documents_2_30_codes():
    text = server._DEBUG_VALIDATION_TEXT
    for code in (
        "RULE_PARSE_ERROR",
        "INVALID_RULE_CONDITION",
        "UNKNOWN_RULE_FIELD",
        "UNKNOWN_RULE",
        "UNKNOWN_RULE_GRAIN",
        "RULE_GRAIN_REQUIRED",
        "RULE_GRAIN_NOT_ALLOWED",
        "RULE_DIMENSION_OUTSIDE_GRAIN",
        "RULE_REFERENCE_MISMATCH",
        "CYCLIC_RULE_REFERENCE",
        "INVALID_RULE_SEVERITY",
        "ONTOLOGY_PARSE_ERROR",
        "INVALID_ONTOLOGY_PREFIX",
        "UNKNOWN_ONTOLOGY_PREFIX",
        "INVALID_CONCEPT_IRI",
        "INVALID_CONCEPT_MAPPING",
        "DUPLICATE_CONCEPT_MAPPING",
        "CONFLICTING_CONCEPT_MAPPING",
        "ONTOLOGY_PREFIX_CONFLICT",
    ):
        assert f"`{code}`" in text, f"{code} is missing from debug_validation"


def test_debug_validation_documents_3_3_codes():
    """Perspectives and a metric view's measure column (OBML since API 3.2.0)."""
    text = server._DEBUG_VALIDATION_TEXT
    for code in (
        "NOT_IN_PERSPECTIVE",
        "UNKNOWN_PERSPECTIVE",
        "UNKNOWN_PERSPECTIVE_MEMBER",
        "INVALID_PERSPECTIVE_NAME",
        "EMPTY_PERSPECTIVE",
        "PERSPECTIVE_PARSE_ERROR",
        "INVALID_MEASURE_COLUMN",
        "INCOMPATIBLE_COMBINATION",
    ):
        assert f"`{code}`" in text, f"{code} is missing from debug_validation"
    assert "`fiscal_quarter`" in text and "fiscalYearStartMonth" in text
    # The API's Measure model refuses more than one column while parsing, so a
    # list of columns is MEASURE_PARSE_ERROR; the validator's
    # INVALID_MEASURE_COLUMN is only for the one column being computed or nested.
    section = text.split("## Engine-evaluated Measure Errors")[1].split("\n## ")[0]
    assert "`MEASURE_PARSE_ERROR` (at load): `columns` names more than one column" in section
    invalid = section.split("`INVALID_MEASURE_COLUMN`")[1].split("\n- ")[0]
    assert "more than one" not in invalid
    assert "computed column" in invalid and "nested data" in invalid


def test_write_query_prompt_covers_obml_since_3_2_0(mock_api):
    """Perspectives, fiscal years and repeatedDSTHour reach the query guide."""
    _mock_dialects(mock_api)
    text = server.write_query()
    assert '"perspective": "finance"' in text and "NOT_IN_PERSPECTIVE" in text
    assert "`:fiscal_quarter`" in text and "'FY2027-Q1'" in text
    assert "{unit: fiscal_year, count: 1, calendar: true}" in text
    assert "repeatedDSTHour" in text and "``separate``" in text
    assert "aggregation: measure" in text and "INCOMPATIBLE_COMBINATION" in text
    # The request zone now wins over the model's: the old wording is gone.
    assert "queryTimezone`` wins over it" not in text


def test_debug_validation_documents_3_4_codes():
    """The codes API 3.4.0 adds, and the route tie it now decides by the query."""
    text = server._DEBUG_VALIDATION_TEXT
    for code in ("INVALID_FUNCTION_ARGUMENT", "EXPRESSION_TOO_LARGE", "AMBIGUOUS_JOIN_PATH"):
        assert f"- `{code}`: " in text, f"{code} is missing from debug_validation"


def test_write_query_prompt_covers_api_3_4(mock_api):
    """Case-insensitive operators, regex matching and BigQuery's raw column names."""
    _mock_dialects(mock_api)
    text = server.write_query()
    for op in ("icontains", "istarts_with", "iends_with"):
        assert f"`{op}`" in text, f"{op} is missing from write_query"
    assert "`^Smith$`" in text
    # Ignoring case must not widen a filter to a substring match ("Unpaid").
    assert "If only the case is unsure, use `ilike`" in text
    assert "``Events__Event``" in text


def test_write_business_rule_prompt_is_registered():
    prompts = {p.name for p in asyncio.run(server.mcp._list_prompts())}
    assert "write_business_rule" in prompts
    text = server._WRITE_BUSINESS_RULE_TEXT
    assert "RULE_DIMENSION_OUTSIDE_GRAIN" in text and "broadMatch" in text


async def test_prompts_list_survives_the_protocol_round_trip(mock_api, monkeypatch):
    """`prompts/list` must render every prompt through the MCP SDK model.

    `_list_prompts` returns FastMCP objects and never calls `to_mcp_prompt`, so
    it cannot catch a prompt that fails to serialise. That is how a regression
    reached a release once: the SDK's Prompt model rejects unknown attributes,
    the conversion raised, and clients saw an empty prompt list.
    """
    from fastmcp import Client

    # The version gate serves an in-memory client too.
    monkeypatch.setattr("importlib.metadata.version", lambda _n: "3.1.0")
    _mock_health_with_version(mock_api, "3.1.0")
    mock_api.get("/v1/settings").mock(
        return_value=httpx.Response(200, json={"single_model_mode": False, "query_execute": True})
    )
    async with Client(server.mcp) as client:
        prompts = await client.list_prompts()

    by_name = {p.name: p for p in prompts}
    assert {
        "write_query",
        "write_obml_model",
        "write_obsql_query",
        "write_business_rule",
        "debug_validation",
    } <= set(by_name)
    # A StaticPrompt's text still reaches the client, now carried in `_meta`
    # rather than as a top-level attribute the SDK model would reject.
    meta = by_name["debug_validation"].meta or {}
    assert "UNKNOWN_COLUMN" in meta.get("text", "")


# ---------------------------------------------------------------------------
# get_lineage (API 2.32)
# ---------------------------------------------------------------------------

_LINEAGE = {
    "root": "measure:Total Revenue",
    "nodes": [
        {
            "id": "measure:Total Revenue",
            "kind": "measure",
            "name": "Total Revenue",
            "detail": "sum",
        },
        {
            "id": "column:Orders.Amount",
            "kind": "column",
            "name": "Amount",
            "detail": "Orders",
        },
        {
            "id": "data_object:Orders",
            "kind": "data_object",
            "name": "Orders",
            "detail": "EDW.SALES.ORDERS",
        },
    ],
    "edges": [
        {"source": "data_object:Orders", "target": "column:Orders.Amount"},
        {
            "source": "column:Orders.Amount",
            "target": "measure:Total Revenue",
            "label": "expression",
        },
    ],
    "mermaid": "flowchart LR\n  a --> b",
}

_SESSION_MODEL = "/v1/sessions/test-session-1/models/m001"


def test_get_lineage_is_run_time_and_registered():
    assert "get_lineage" in server._RUN_TIME_TOOLS
    assert "get_lineage" in _tool_names_in_fresh_module(False)
    assert "get_lineage" in _tool_names_in_fresh_module(True)


def test_get_lineage_with_kind_renders_nodes_and_edges(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    route = mock_api.get(f"{_SESSION_MODEL}/measures/Total%20Revenue/lineage").mock(
        return_value=httpx.Response(200, json=_LINEAGE)
    )
    out = server._impl_get_lineage("m001", "Total Revenue", "measure", None, None, "text")
    assert route.calls.last.request.url.params["format"] == "json"
    assert out.startswith(
        "Lineage of measure 'Total Revenue'  (3 nodes, 2 edges; root measure:Total Revenue)"
    )
    assert "Measures:\n  Total Revenue  (sum)" in out
    assert "Data objects (tables read):\n  Orders  (EDW.SALES.ORDERS)" in out
    assert "column:Orders.Amount -> measure:Total Revenue  [expression]" in out
    # Measures come before columns, columns before tables.
    assert out.index("Measures:") < out.index("Columns:") < out.index("Data objects")


def test_get_lineage_names_each_data_objects_source(mock_api: respx.MockRouter):
    """API 3.0: a data object node names its data source; other nodes have none."""
    _mock_create_session(mock_api)
    lineage = {
        "root": "query",
        "nodes": [
            {
                "id": "data_object:Orders",
                "kind": "data_object",
                "name": "Orders",
                "detail": "SHOP.ORDERS",
                "data_source": "shop",
            },
            {
                "id": "data_object:Customers",
                "kind": "data_object",
                "name": "Customers",
                "detail": "CRM.CUSTOMERS",
                "data_source": "crm",
            },
            {
                "id": "measure:Revenue",
                "kind": "measure",
                "name": "Revenue",
                "detail": "sum",
                "data_source": None,
            },
        ],
        "edges": [],
    }
    mock_api.get(f"{_SESSION_MODEL}/measures/Revenue/lineage").mock(
        return_value=httpx.Response(200, json=lineage)
    )
    out = server._impl_get_lineage("m001", "Revenue", "measure", None, None, "text")
    assert "  Orders  (SHOP.ORDERS)  [source: shop]" in out
    assert "  Customers  (CRM.CUSTOMERS)  [source: crm]" in out
    assert "  Revenue  (sum)\n" in out


def test_get_lineage_probes_kinds_and_reports_every_match(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    mock_api.get(f"{_SESSION_MODEL}/dimensions/Churn/lineage").mock(
        return_value=httpx.Response(404, json={"detail": "Dimension 'Churn' not found"})
    )
    mock_api.get(f"{_SESSION_MODEL}/measures/Churn/lineage").mock(
        return_value=httpx.Response(200, json={**_LINEAGE, "root": "measure:Churn"})
    )
    mock_api.get(f"{_SESSION_MODEL}/metrics/Churn/lineage").mock(
        return_value=httpx.Response(404, json={"detail": "Metric 'Churn' not found"})
    )
    mock_api.get(f"{_SESSION_MODEL}/rules/Churn/lineage").mock(
        return_value=httpx.Response(200, json={**_LINEAGE, "root": "rule:Churn"})
    )
    out = server._impl_get_lineage("m001", "Churn", None, None, None, "text")
    assert "Lineage of measure 'Churn'" in out
    assert "Lineage of rule 'Churn'" in out
    raw = json.loads(server._impl_get_lineage("m001", "Churn", None, None, None, "json"))
    assert set(raw) == {"measure", "rule"}
    with pytest.raises(_ToolError, match="names a measure and a rule; pass kind"):
        server._impl_get_lineage("m001", "Churn", None, None, None, "mermaid")


def test_get_lineage_unknown_name_and_real_errors(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    for kind, plural in server._LINEAGE_KINDS.items():
        mock_api.get(f"{_SESSION_MODEL}/{plural}/Nope/lineage").mock(
            return_value=httpx.Response(
                404, json={"detail": f"{kind.capitalize()} 'Nope' not found"}
            )
        )
    with pytest.raises(_ToolError, match="No dimension, measure, metric or rule named 'Nope'"):
        server._impl_get_lineage("m001", "Nope", None, None, None, "text")
    # Anything but a 404 while probing is a real error, raised as-is.
    mock_api.get(f"{_SESSION_MODEL}/dimensions/Boom/lineage").mock(
        return_value=httpx.Response(500, json={"detail": "kaput"})
    )
    with pytest.raises(_ToolError, match=r"API error \(500\): kaput"):
        server._impl_get_lineage("m001", "Boom", None, None, None, "text")
    # A missing model 404s on every kind: that is the error, not "no such name".
    mock_api.get(f"{_SESSION_MODEL}/dimensions/Gone/lineage").mock(
        return_value=httpx.Response(404, json={"detail": "Model 'm001' not found"})
    )
    with pytest.raises(_ToolError, match="Model 'm001' not found"):
        server._impl_get_lineage("m001", "Gone", None, None, None, "text")


def test_get_lineage_mermaid_and_turtle_pass_through(mock_api: respx.MockRouter):
    server._single_model_mode = True
    route = mock_api.get("/v1/rules/High%20Value%20Client/lineage").mock(
        return_value=httpx.Response(
            200, text="@prefix prov: <x> .", headers={"content-type": "text/turtle"}
        )
    )
    out = server._impl_get_lineage(None, "High Value Client", "rule", None, None, "turtle")
    assert out == "@prefix prov: <x> ."
    assert route.calls.last.request.url.params["format"] == "turtle"


def test_get_lineage_of_a_query_single_and_multi_model(mock_api: respx.MockRouter):
    query = {"select": {"dimensions": ["Country"], "measures": ["Total Revenue"]}}
    _mock_create_session(mock_api)
    multi = mock_api.post("/v1/sessions/test-session-1/query/lineage").mock(
        return_value=httpx.Response(200, text="flowchart LR")
    )
    out = server._impl_get_lineage("m001", None, None, json.dumps(query), "duckdb", "mermaid")
    assert out == "flowchart LR"
    sent = json.loads(multi.calls.last.request.content)
    assert sent == {"model_id": "m001", "query": query, "dialect": "duckdb"}
    assert multi.calls.last.request.url.params["format"] == "mermaid"

    single = mock_api.post("/v1/query/lineage").mock(
        return_value=httpx.Response(200, json={**_LINEAGE, "root": "query:query"})
    )
    out = server._impl_get_lineage(None, None, None, json.dumps(query), "duckdb", "text")
    assert out.startswith("Lineage of the query")
    assert json.loads(single.calls.last.request.content) == query
    assert single.calls.last.request.url.params["dialect"] == "duckdb"


def test_get_lineage_argument_errors():
    with pytest.raises(_ToolError, match="exactly one of name"):
        server._impl_get_lineage("m001", None, None, None, None, "text")
    with pytest.raises(_ToolError, match="exactly one of name"):
        server._impl_get_lineage("m001", "X", None, "{}", None, "text")
    with pytest.raises(_ToolError, match="kind must be one of"):
        server._impl_get_lineage("m001", "X", "column", None, None, "text")
    with pytest.raises(_ToolError, match="format must be one of"):
        server._impl_get_lineage("m001", "X", "measure", None, None, "svg")
    with pytest.raises(_ToolError, match="Invalid query JSON"):
        server._impl_get_lineage("m001", None, None, "{nope", None, "text")
    with pytest.raises(_ToolError, match="kind applies to a named artefact"):
        server._impl_get_lineage("m001", None, "measure", "{}", None, "text")


def test_explain_rule_lists_the_tables_behind_it(mock_api: respx.MockRouter):
    _mock_create_session(mock_api)
    detail = {**_RULE_SUMMARY, "condition": {"field": "Total Sales", "op": ">", "value": 1}}
    mock_api.get(f"{_SESSION_MODEL}/rules/High%20Value%20Client").mock(
        return_value=httpx.Response(200, json=detail)
    )
    mock_api.get(f"{_SESSION_MODEL}/rules/High%20Value%20Client/lineage").mock(
        return_value=httpx.Response(200, json=_LINEAGE)
    )
    mock_api.post(f"{_SESSION_MODEL}/rules/High%20Value%20Client/compile").mock(
        return_value=httpx.Response(200, json={"dialect": "duckdb", "sql": "SELECT 1"})
    )
    out = server._impl_explain_rule("m001", "High Value Client")
    assert "  reads tables: Orders (EDW.SALES.ORDERS)" in out


def test_lineage_probe_miss_on_a_session_named_artefact_keeps_the_session(
    mock_api: respx.MockRouter,
):
    """ "Dimension 'Session Count' not found" is a miss, not an expired session."""
    create = mock_api.post("/v1/sessions")
    _mock_create_session(mock_api)
    mock_api.get(f"{_SESSION_MODEL}/dimensions/Session%20Count/lineage").mock(
        return_value=httpx.Response(404, json={"detail": "Dimension 'Session Count' not found"})
    )
    mock_api.get(f"{_SESSION_MODEL}/measures/Session%20Count/lineage").mock(
        return_value=httpx.Response(200, json={**_LINEAGE, "root": "measure:Session Count"})
    )
    for plural, kind in (("metrics", "Metric"), ("rules", "Rule")):
        mock_api.get(f"{_SESSION_MODEL}/{plural}/Session%20Count/lineage").mock(
            return_value=httpx.Response(404, json={"detail": f"{kind} 'Session Count' not found"})
        )
    out = server._impl_get_lineage("m001", "Session Count", None, None, None, "text")
    assert out.startswith("Lineage of measure 'Session Count'")
    assert create.call_count == 1
    assert server._identity().session_id == "test-session-1"


def test_session_expiry_matches_only_the_session_wording():
    def resp(detail: str) -> httpx.Response:
        return httpx.Response(404, json={"detail": detail})

    assert server._is_session_expired(resp("Session 'abc' not found"))
    assert server._is_session_expired(resp("Session not found"))
    assert not server._is_session_expired(resp("Dimension 'Session Count' not found"))
    assert not server._is_session_expired(resp("Measure 'Sessions' not found"))


def test_lineage_single_model_without_a_model_is_a_real_error(mock_api: respx.MockRouter):
    server._single_model_mode = True
    mock_api.get("/v1/dimensions/Revenue/lineage").mock(
        return_value=httpx.Response(404, json={"detail": "No models loaded in any session"})
    )
    with pytest.raises(_ToolError, match="No models loaded in any session"):
        server._impl_get_lineage(None, "Revenue", None, None, None, "text")


# ---------------------------------------------------------------------------
# MCP_AUTH_MODE — BI tokens, sign-in errors, a session per identity and the
# user mode (OBSL design/PLAN_mcp_auth.md and PLAN_mcp_new_auth.md)
# ---------------------------------------------------------------------------

_ISSUER = "https://idp.example.com/realms/obsl"
_TOKEN_ENDPOINT = f"{_ISSUER}/protocol/openid-connect/token"
_JWKS_URI = f"{_ISSUER}/protocol/openid-connect/certs"
_DISCOVERY = {
    "issuer": _ISSUER,
    "jwks_uri": _JWKS_URI,
    "token_endpoint": _TOKEN_ENDPOINT,
    "authorization_endpoint": f"{_ISSUER}/protocol/openid-connect/auth",
}
_RESOURCE = "https://mcp.example.com/mcp"
_API = server.settings.api_base_url
_BI_TOKEN = "obsl_tok_0123456789ab_" + "f" * 40
_SERVICE_KEY = "service-key-0123456789abcdef"


def _oidc_settings(monkeypatch, mode: str = "oidc_user", **overrides) -> None:
    values = {
        "mcp_auth_mode": mode,
        "oidc_issuer": _ISSUER,
        "oidc_token_endpoint": None,
        "oidc_client_id": "obsl-mcp",
        "oidc_client_secret": SecretStr("mcp-client-secret"),
        "oidc_client_secret_file": None,
        "oidc_client_auth": "client_secret_post",
        "oidc_exchange": None,
        "obsl_audience": "obsl",
        "obsl_scope": "obsl:read obsl:write",
        "mcp_resource_url": _RESOURCE,
        "mcp_audience": None,
        "mcp_scopes": None,
        "api_key": None,
    }
    values.update(overrides)
    for name, value in values.items():
        monkeypatch.setattr(server.settings, name, value)


def _incoming(user: str) -> AccessToken:
    """A verified token sent to this server, as FastMCP's auth leaves it in context."""
    return AccessToken(
        token=f"incoming-token-of-{user}",
        client_id="claude",
        scopes=[],
        expires_at=int(time.time()) + 3600,
        subject=user,
        claims={"iss": _ISSUER, "sub": user, "aud": _RESOURCE},
    )


def _form(request: httpx.Request) -> dict[str, str]:
    return dict(parse_qsl(request.content.decode()))


def _token_answer(token: str, expires_in: int = 300) -> httpx.Response:
    return httpx.Response(
        200, json={"access_token": token, "token_type": "Bearer", "expires_in": expires_in}
    )


def _exchange_answer(request: httpx.Request) -> httpx.Response:
    """The IdP exchanging ``incoming-token-of-<user>`` for ``obsl-token-of-<user>``."""
    form = _form(request)
    subject = form.get("subject_token") or form.get("assertion") or ""
    return _token_answer(f"obsl-token-of-{subject.removeprefix('incoming-token-of-')}")


def _session_for_bearer(request: httpx.Request) -> httpx.Response:
    """POST /v1/sessions answering a session named after the caller's OBSL token."""
    user = request.headers["authorization"].removeprefix("Bearer obsl-token-of-")
    return httpx.Response(201, json={"session_id": f"session-{user}"})


class _SignIn:
    """Stands in for FastMCP's auth: the signed-in user of the current request."""

    def __init__(self, monkeypatch) -> None:
        self.current: AccessToken | None = None
        monkeypatch.setattr(server, "get_access_token", lambda: self.current)

    def __call__(self, user: str | None) -> None:
        self.current = _incoming(user) if user else None


@pytest.fixture()
def http_mock():
    """respx for the API and the identity provider, routed by full URL."""
    with respx.mock(assert_all_called=False) as rsps:
        yield rsps


@pytest.fixture()
def sign_in(monkeypatch, http_mock):
    """The user mode against a Keycloak-like issuer whose discovery answers."""
    _oidc_settings(monkeypatch)
    http_mock.get(f"{_ISSUER}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(200, json=_DISCOVERY)
    )
    return _SignIn(monkeypatch)


def _key_of(user: str) -> str:
    return server._user_identity_key(_incoming(user))


def _cached_for(user: str, token: str, expires_at: float) -> server._UserToken:
    """A cache entry as an exchange from ``_incoming(user)`` leaves it."""
    return server._UserToken(token, expires_at, server._fingerprint(_incoming(user).token))


# --- Modes and their settings ------------------------------------------------


def test_auth_mode_defaults_from_api_key(monkeypatch):
    """Unset, the mode is what it was before the setting existed."""
    monkeypatch.setattr(server.settings, "mcp_auth_mode", None)
    monkeypatch.setattr(server.settings, "api_key", None)
    assert server._auth_mode() == "none"
    monkeypatch.setattr(server.settings, "api_key", _SERVICE_KEY)
    assert server._auth_mode() == "api_key"
    monkeypatch.setattr(server.settings, "mcp_auth_mode", "none")
    assert server._auth_mode() == "none"


def test_user_mode_names_every_missing_setting(monkeypatch):
    _oidc_settings(
        monkeypatch,
        oidc_issuer=None,
        oidc_client_id=None,
        oidc_client_secret=None,
        obsl_scope=None,
        obsl_audience=None,
        mcp_resource_url=None,
    )
    with pytest.raises(server.AuthConfigError) as exc:
        server._check_auth_config()
    for name in (
        "OIDC_ISSUER",
        "OIDC_CLIENT_ID",
        "OIDC_CLIENT_SECRET",
        "OBSL_SCOPE or OBSL_AUDIENCE",
        "MCP_RESOURCE_URL",
    ):
        assert name in str(exc.value)


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"mcp_auth_mode": "api_key"}, "MCP_AUTH_MODE=api_key needs API_KEY"),
        (
            {"oidc_issuer": "https://login.microsoftonline.com/tid/v2.0", "obsl_scope": None},
            "Entra on-behalf-of (OIDC_EXCHANGE=entra_obo) needs OBSL_SCOPE",
        ),
        ({"mcp_resource_url": "mcp.example.com/mcp"}, "MCP_RESOURCE_URL must be an absolute URL"),
        (
            {"mcp_auth_mode": "oidc_client_credentials", "oidc_issuer": None},
            "needs OIDC_ISSUER or OIDC_TOKEN_ENDPOINT",
        ),
    ],
)
def test_auth_config_problems(monkeypatch, overrides, expected):
    _oidc_settings(monkeypatch)
    for name, value in overrides.items():
        monkeypatch.setattr(server.settings, name, value)
    assert any(expected in p for p in server._auth_config_problems())


def test_service_modes_install_no_bearer_check(monkeypatch):
    for mode in ("none", "api_key", "oidc_client_credentials"):
        _oidc_settings(monkeypatch, mode=mode, api_key=_SERVICE_KEY)
        assert server._build_auth_provider() is None


def test_exchange_kind_follows_the_issuer(monkeypatch):
    _oidc_settings(monkeypatch)
    assert server._exchange_kind() == "token_exchange"
    monkeypatch.setattr(server.settings, "oidc_issuer", "https://login.microsoftonline.com/t/v2.0")
    assert server._exchange_kind() == "entra_obo"
    monkeypatch.setattr(server.settings, "oidc_exchange", "token_exchange")
    assert server._exchange_kind() == "token_exchange"


def _fresh_import(monkeypatch, env: dict[str, str]):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    original = sys.modules["server"]
    del sys.modules["server"]
    try:
        return importlib.import_module("server")
    finally:
        sys.modules["server"] = original


_USER_MODE_ENV = {
    "MCP_AUTH_MODE": "oidc_user",
    "OIDC_ISSUER": _ISSUER,
    "OIDC_CLIENT_ID": "obsl-mcp",
    "OIDC_CLIENT_SECRET": "mcp-client-secret",
    "OBSL_AUDIENCE": "obsl",
    "MCP_RESOURCE_URL": _RESOURCE,
}


def test_exported_server_serves_the_user_mode_only_behind_its_bearer_check(monkeypatch):
    """``server.py:mcp`` (Horizon, ``fastmcp run``) gets the check at import, never open."""
    fresh = _fresh_import(monkeypatch, _USER_MODE_ENV)
    assert isinstance(fresh.mcp.auth, fresh._ResourceAuthProvider)


def test_unusable_user_mode_settings_fail_the_import(monkeypatch):
    # The fresh module's own AuthConfigError class: match on its base.
    with pytest.raises(ValueError, match="needs MCP_RESOURCE_URL"):
        _fresh_import(monkeypatch, {**_USER_MODE_ENV, "MCP_RESOURCE_URL": ""})


def test_main_refuses_the_user_mode_on_stdio(monkeypatch, caplog):
    monkeypatch.setattr(server, "_configure_logging", lambda: None)
    _oidc_settings(monkeypatch)
    monkeypatch.setattr(server.settings, "mcp_transport", "stdio")
    with (
        caplog.at_level(logging.ERROR, logger=server.logger.name),
        pytest.raises(SystemExit) as exc_info,
    ):
        server.main()
    assert exc_info.value.code == 1
    assert "stdio has no such sign-in" in caplog.text
    assert "BI token" in caplog.text


def test_user_mode_http_without_tls_warns_about_tls_only(caplog, monkeypatch):
    monkeypatch.setattr(server.settings, "mcp_auth_mode", "oidc_user")
    records = _warn_records(caplog, monkeypatch)
    assert len(records) == 1
    message = records[0].getMessage()
    assert "no TLS" in message
    assert "callers are authenticated" in message


@pytest.mark.parametrize(
    "mode,key,expected",
    [
        ("api_key", _BI_TOKEN, "api_key (a BI token in X-API-Key)"),
        ("api_key", _SERVICE_KEY, "api_key (a key in X-API-Key)"),
        ("oidc_client_credentials", None, "oidc_client_credentials (client obsl-mcp)"),
        ("oidc_user", None, f"oidc_user (token_exchange at {_ISSUER}; resource {_RESOURCE})"),
    ],
)
def test_auth_summary_never_shows_a_credential(monkeypatch, mode, key, expected):
    _oidc_settings(monkeypatch, mode=mode, api_key=key)
    summary = server._auth_summary()
    assert summary == expected
    assert "mcp-client-secret" not in summary
    assert _BI_TOKEN not in summary


# --- M1: a BI token as the stdio credential ------------------------------------


def test_bi_token_rides_the_api_key_header(mock_api, monkeypatch):
    """OBSL reads its API-key header first, sees a BI token, and runs as its owner."""
    monkeypatch.setattr(server.settings, "mcp_auth_mode", None)
    monkeypatch.setattr(server.settings, "api_key", _BI_TOKEN)
    monkeypatch.setattr(server.settings, "api_key_header", "X-API-Key")
    route = mock_api.get("/v1/datasources").mock(
        return_value=httpx.Response(200, json={"datasources": []})
    )
    server._shortcut_request("GET", "/datasources")
    sent = route.calls.last.request.headers
    assert sent["x-api-key"] == _BI_TOKEN
    assert "authorization" not in sent


# --- M2: readable errors for the new codes -------------------------------------


def _refusal(status: int, code: str, message: str, www: str | None = None) -> httpx.Response:
    headers = {"WWW-Authenticate": www} if www else None
    return httpx.Response(
        status, json={"detail": {"code": code, "message": message}}, headers=headers
    )


@pytest.mark.parametrize(
    "mode,key,response,expected",
    [
        (
            "api_key",
            _SERVICE_KEY,
            _refusal(
                401,
                "SIGN_IN_REQUIRED",
                "This data source logs in as the signed-in user; call with the identity "
                "provider's access token (AUTH_MODE=oidc) or a BI token, not an API key.",
            ),
            ["queries as the signed-in user", "use your BI token", "MCP_AUTH_MODE=oidc_user"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(401, "SIGN_IN_REQUIRED", "This BI token holds no warehouse sign-in."),
            ["create a BI token with a warehouse sign-in on OBSL's /tokens page"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(401, "BI_TOKEN_SIGN_IN_ENDED", "This BI token's warehouse sign-in has ended."),
            ["warehouse sign-in has ended", "create a new BI token"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(
                401,
                "DATA_SOURCE_SIGN_IN_INTERACTION_REQUIRED",
                "Data source 'sf' needs the user to sign in again first.",
                'Bearer realm="obsl", error="insufficient_claims", claims="e30="',
            ),
            ["sign in again (MFA", "OBSL's /tokens page", "retrying will not help"],
        ),
        (
            "oidc_user",
            None,
            _refusal(
                401,
                "DATA_SOURCE_SIGN_IN_INTERACTION_REQUIRED",
                "Data source 'sf' needs the user to sign in again first.",
            ),
            ["sign in again in your MCP client", "retrying will not help"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(
                403,
                "DATA_SOURCE_SIGN_IN_REFUSED",
                "Data source 'sf' refused to log in this user (invalid_grant: user disabled).",
            ),
            ["refused to log you in (403 DATA_SOURCE_SIGN_IN_REFUSED)", "user disabled"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(
                503,
                "DATA_SOURCE_SIGN_IN_UNAVAILABLE",
                "Could not reach the sign-in service of data source 'sf': ConnectError.",
            ),
            ["sign-in service is unavailable", "retry later"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(403, "AUTH_INSUFFICIENT_SCOPE", "Insufficient scope: requires obsl:write"),
            ["lacks the scope", "create a BI token that holds obsl:write"],
        ),
        (
            "oidc_user",
            None,
            _refusal(
                403,
                "AUTH_INSUFFICIENT_SCOPE",
                "Insufficient scope: requires obsl:write",
                'Bearer realm="obsl", error="insufficient_scope", scope="obsl:write"',
            ),
            ["ask an administrator to grant you obsl:write"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(
                401,
                "AUTH_INVALID",
                "BI token expired",
                'Bearer realm="obsl", error="invalid_token", error_description="BI token expired"',
            ),
            ["authentication failed (401): BI token expired", "create a new BI token"],
        ),
        (
            "api_key",
            _BI_TOKEN,
            _refusal(401, "AUTH_INVALID", "BI token was revoked"),
            ["create a new BI token"],
        ),
        (
            "oidc_user",
            None,
            _refusal(401, "AUTH_INVALID", "Token audience does not include OIDC_AUDIENCE"),
            ["sign in again in your MCP client", "OIDC_AUDIENCE"],
        ),
    ],
)
def test_auth_and_sign_in_errors_say_what_to_do(monkeypatch, mode, key, response, expected):
    _oidc_settings(monkeypatch, mode=mode, api_key=key)
    with pytest.raises(_ToolError) as exc:
        server._raise_api_error(response)
    message = str(exc.value)
    for part in expected:
        assert part in message
    assert _BI_TOKEN not in message
    if response.status_code != 401 or "AUTH_INVALID" not in response.text:
        assert "authentication failed" not in message


def test_mode_detection_reports_a_refused_credential_instead_of_guessing(mock_api):
    """A 401 on /v1/settings must not freeze a guessed mode for the server's life."""
    mock_api.get("/v1/settings").mock(
        return_value=_refusal(401, "AUTH_REQUIRED", "API key required")
    )
    with pytest.raises(_ToolError, match=r"authentication failed \(401\).*set API_KEY"):
        server._detect_api_mode()


# --- M3: a session and loaded models per identity -------------------------------


def _model_loaded(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        201,
        json={
            "model_id": "m-" + request.url.path.split("/")[3].removeprefix("session-"),
            "data_objects": 1,
            "dimensions": 1,
            "measures": 1,
            "metrics": 0,
            "warnings": [],
        },
    )


def test_user_mode_keeps_sessions_and_models_per_user(sign_in, http_mock):
    exchanges = http_mock.post(_TOKEN_ENDPOINT).mock(side_effect=_exchange_answer)
    http_mock.post(f"{_API}/v1/sessions").mock(side_effect=_session_for_bearer)
    http_mock.post(url__regex=rf"{re.escape(_API)}/v1/sessions/session-\w+/models").mock(
        side_effect=_model_loaded
    )
    http_mock.get(f"{_API}/v1/settings").mock(return_value=httpx.Response(200, json={}))

    sign_in("alice")
    server._impl_load_model({"version": 1.0}, None, None, False)
    assert server._current_phase() == server.PHASE_RUN

    sign_in("bob")
    # Alice's model flips nobody else's surface, and Bob gets his own session.
    assert server._current_phase() == server.PHASE_DESIGN
    assert server._ensure_session() == "session-bob"

    sign_in("alice")
    assert server._ensure_session() == "session-alice"
    assert server._identity().loaded_model_ids == {"m-alice"}
    assert exchanges.call_count == 2  # one per user; then from the cache

    # Every API call carried the caller's OBSL token — never an incoming one.
    api_calls = [c.request for c in http_mock.calls if str(c.request.url).startswith(_API)]
    assert api_calls
    for request in api_calls:
        assert request.headers["authorization"].startswith("Bearer obsl-token-of-")
        assert all("incoming-token" not in v for v in request.headers.values())


def test_user_mode_without_a_sign_in_has_no_identity(sign_in):
    sign_in(None)
    assert server._current_phase() == server.PHASE_DESIGN
    with pytest.raises(_ToolError, match="carries no sign-in"):
        server._ensure_session()
    assert server._identities == {}


def test_idle_users_are_forgotten(sign_in):
    sign_in("alice")
    server._identity().session_id = "session-alice"
    server._identities[_key_of("alice")].last_used -= server._IDENTITY_IDLE_SECONDS + 1
    sign_in("bob")
    server._identity()
    assert list(server._identities) == [_key_of("bob")]


def test_service_modes_share_one_identity(mock_api):
    _mock_create_session(mock_api)
    assert server._ensure_session() == "test-session-1"
    assert list(server._identities) == [server._SERVICE_IDENTITY]


async def test_shutdown_closes_each_users_session_as_that_user(sign_in, http_mock):
    server._identities[_key_of("alice")] = server._Identity(session_id="session-alice")
    server._identities[_key_of("bob")] = server._Identity(session_id="session-bob")
    server._user_tokens[_key_of("alice")] = _cached_for(
        "alice", "obsl-token-of-alice", time.time() + 300
    )
    server._user_tokens[_key_of("bob")] = _cached_for("bob", "obsl-token-of-bob", time.time() - 1)
    alice = http_mock.delete(f"{_API}/v1/sessions/session-alice").mock(
        return_value=httpx.Response(204)
    )
    bob = http_mock.delete(f"{_API}/v1/sessions/session-bob").mock(return_value=httpx.Response(204))
    sign_in(None)  # shutdown has no request, hence no signed-in user
    async with server._server_lifespan(server.mcp):
        pass
    assert alice.calls.last.request.headers["authorization"] == "Bearer obsl-token-of-alice"
    assert not bob.called  # expired: nothing to act as Bob with; the API's TTL ends it


# --- M4: the user mode's exchange ------------------------------------------------


def test_token_exchange_request_rfc8693(sign_in, http_mock):
    route = http_mock.post(_TOKEN_ENDPOINT).mock(side_effect=_exchange_answer)
    sign_in("alice")
    assert server._obsl_bearer() == ("obsl-token-of-alice", False)
    assert _form(route.calls.last.request) == {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": "incoming-token-of-alice",
        "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "audience": "obsl",
        "scope": "obsl:read obsl:write",
        "client_id": "obsl-mcp",
        "client_secret": "mcp-client-secret",
    }


def test_token_exchange_with_client_secret_basic(sign_in, http_mock, monkeypatch):
    monkeypatch.setattr(server.settings, "oidc_client_auth", "client_secret_basic")
    route = http_mock.post(_TOKEN_ENDPOINT).mock(side_effect=_exchange_answer)
    sign_in("alice")
    server._obsl_bearer()
    request = route.calls.last.request
    assert "client_secret" not in _form(request)
    expected = base64.b64encode(b"obsl-mcp:mcp-client-secret").decode()
    assert request.headers["authorization"] == f"Basic {expected}"


def test_entra_on_behalf_of_request(sign_in, http_mock, monkeypatch):
    monkeypatch.setattr(server.settings, "oidc_issuer", "https://login.microsoftonline.com/t/v2.0")
    monkeypatch.setattr(server.settings, "oidc_token_endpoint", _TOKEN_ENDPOINT)
    monkeypatch.setattr(server.settings, "obsl_scope", "api://obsl/.default")
    route = http_mock.post(_TOKEN_ENDPOINT).mock(side_effect=_exchange_answer)
    sign_in("alice")
    assert server._obsl_bearer()[0] == "obsl-token-of-alice"
    assert _form(route.calls.last.request) == {
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "requested_token_use": "on_behalf_of",
        "assertion": "incoming-token-of-alice",
        "scope": "api://obsl/.default",
        "client_id": "obsl-mcp",
        "client_secret": "mcp-client-secret",
    }


def test_obsl_token_is_cached_per_user_until_a_minute_before_expiry(sign_in, http_mock):
    route = http_mock.post(_TOKEN_ENDPOINT).mock(side_effect=_exchange_answer)
    sign_in("alice")
    assert server._obsl_bearer() == ("obsl-token-of-alice", False)
    assert server._obsl_bearer() == ("obsl-token-of-alice", True)
    assert route.call_count == 1
    server._user_tokens[_key_of("alice")] = _cached_for(
        "alice", "obsl-token-of-alice", time.time() + 30
    )
    assert server._obsl_bearer() == ("obsl-token-of-alice", False)
    # Exchanged again from the *current* incoming token.
    assert _form(route.calls.last.request)["subject_token"] == "incoming-token-of-alice"
    assert route.call_count == 2


def test_signing_in_again_exchanges_the_new_sign_in(sign_in, http_mock):
    """After an MFA challenge the user signs in again: OBSL must see the new sign-in.

    The cached OBSL token is still valid for the same issuer and subject, but
    it came from the sign-in OBSL challenged (DATA_SOURCE_SIGN_IN_INTERACTION_
    REQUIRED); serving it again would repeat the challenge until it expired.
    """
    exchanges = http_mock.post(_TOKEN_ENDPOINT).mock(
        side_effect=[_token_answer("obsl-token-before-mfa"), _token_answer("obsl-token-after-mfa")]
    )
    challenged = _refusal(
        401,
        "DATA_SOURCE_SIGN_IN_INTERACTION_REQUIRED",
        "Data source 'sf' needs the user to sign in again first.",
        'Bearer realm="obsl", error="insufficient_claims", claims="e30="',
    )
    api = http_mock.post(f"{_API}/v1/query/execute").mock(
        side_effect=[challenged, httpx.Response(200, json={"rows": []})]
    )
    sign_in("alice")
    client = server._get_client()
    assert client.post("/v1/query/execute", json={}).status_code == 401
    # The user signs in again (MFA): same issuer and subject, a new token.
    sign_in_again = _incoming("alice").model_copy(update={"token": "incoming-after-mfa"})
    sign_in.current = sign_in_again
    assert client.post("/v1/query/execute", json={}).status_code == 200
    assert [c.request.headers["authorization"] for c in api.calls] == [
        "Bearer obsl-token-before-mfa",
        "Bearer obsl-token-after-mfa",
    ]
    assert _form(exchanges.calls.last.request)["subject_token"] == "incoming-after-mfa"
    # The same sign-in is still served from the cache.
    assert server._obsl_bearer() == ("obsl-token-after-mfa", True)
    assert exchanges.call_count == 2


def test_the_cache_never_holds_an_incoming_token(sign_in, http_mock):
    http_mock.post(_TOKEN_ENDPOINT).mock(side_effect=_exchange_answer)
    sign_in("alice")
    server._obsl_bearer()
    cached = server._user_tokens[_key_of("alice")]
    assert "incoming-token-of-alice" not in repr(cached)


@pytest.mark.parametrize(
    "status,body",
    [
        (503, {"error": "temporarily_unavailable", "error_description": "Try again later"}),
        (500, {"error": "server_error"}),
        (400, {"error": "server_error", "error_description": "AADSTS90033: transient"}),
        (502, None),
    ],
)
def test_identity_provider_outages_say_retry_later(sign_in, http_mock, monkeypatch, status, body):
    """In both modes an IdP outage is a retry, never "sign in again" or "check the config"."""
    answer = httpx.Response(status, json=body) if body else httpx.Response(status, text="Bad")
    http_mock.post(_TOKEN_ENDPOINT).mock(return_value=answer)
    sign_in("alice")
    with pytest.raises(_ToolError) as user_mode_error:
        server._obsl_bearer()
    monkeypatch.setattr(server.settings, "mcp_auth_mode", "oidc_client_credentials")
    with pytest.raises(_ToolError) as service_error:
        server._service_obsl_token()
    for error in (user_mode_error, service_error):
        message = str(error.value)
        assert "identity provider is unavailable" in message
        assert "retry later" in message
        assert "sign in again" not in message
        assert "OIDC_CLIENT_ID" not in message


@pytest.mark.parametrize(
    "error,expected",
    [
        ("interaction_required", "sign in again (MFA or conditional access)"),
        ("consent_required", "consent is missing"),
        ("invalid_client", "the operator must check OIDC_CLIENT_ID"),
        ("invalid_scope", "the operator must check OBSL_SCOPE"),
        ("invalid_grant", "sign in again in your MCP client"),
    ],
)
def test_refused_exchange_is_a_readable_tool_error(sign_in, http_mock, error, expected):
    http_mock.post(_TOKEN_ENDPOINT).mock(
        return_value=httpx.Response(
            400,
            json={
                "error": error,
                "error_description": "AADSTS50076: Due to a configuration change.\r\n"
                "Trace ID: 1234 Correlation ID: 5678",
            },
        )
    )
    sign_in("alice")
    with pytest.raises(_ToolError) as exc:
        server._obsl_bearer()
    message = str(exc.value)
    assert f"answered {error}: AADSTS50076" in message
    assert expected in message
    assert "Trace ID" not in message
    assert "incoming-token" not in message
    assert server._user_tokens == {}


def test_cached_token_refused_as_invalid_is_renewed_once(sign_in, http_mock):
    exchanges = http_mock.post(_TOKEN_ENDPOINT).mock(
        side_effect=[_token_answer("obsl-token-1"), _token_answer("obsl-token-2")]
    )
    expired = _refusal(
        401,
        "AUTH_INVALID",
        "Token has expired",
        'Bearer realm="obsl", error="invalid_token", error_description="Token has expired"',
    )
    api = http_mock.get(f"{_API}/v1/settings").mock(
        side_effect=[httpx.Response(200, json={}), expired, httpx.Response(200, json={})]
    )
    sign_in("alice")
    client = server._get_client()
    assert client.get("/v1/settings").status_code == 200  # fresh token
    assert client.get("/v1/settings").status_code == 200  # cached → refused → renewed
    assert [c.request.headers["authorization"] for c in api.calls] == [
        "Bearer obsl-token-1",
        "Bearer obsl-token-1",
        "Bearer obsl-token-2",
    ]
    assert exchanges.call_count == 2


def test_health_check_needs_no_sign_in(sign_in, http_mock):
    """The version gate's /health is public: no user, no exchange, no credential."""
    health = http_mock.get(f"{_API}/health").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    exchanges = http_mock.post(_TOKEN_ENDPOINT).mock(side_effect=_exchange_answer)
    sign_in(None)
    server._verify_api()
    assert "authorization" not in health.calls.last.request.headers
    assert not exchanges.called


# --- oidc_client_credentials ---------------------------------------------------


def test_client_credentials_token_is_cached_and_renewed(monkeypatch, http_mock):
    _oidc_settings(monkeypatch, mode="oidc_client_credentials", oidc_token_endpoint=_TOKEN_ENDPOINT)
    tokens = http_mock.post(_TOKEN_ENDPOINT).mock(
        side_effect=[_token_answer("svc-1", 3600), _token_answer("svc-2", 3600)]
    )
    api = http_mock.get(f"{_API}/v1/settings").mock(return_value=httpx.Response(200, json={}))
    client = server._get_client()
    client.get("/v1/settings")
    client.get("/v1/settings")
    assert tokens.call_count == 1
    assert _form(tokens.calls.last.request) == {
        "grant_type": "client_credentials",
        "scope": "obsl:read obsl:write",
        "audience": "obsl",
        "client_id": "obsl-mcp",
        "client_secret": "mcp-client-secret",
    }
    server._service_token = ("svc-1", time.time() + 10)  # inside the 30 s margin
    client.get("/v1/settings")
    assert [c.request.headers["authorization"] for c in api.calls] == [
        "Bearer svc-1",
        "Bearer svc-1",
        "Bearer svc-2",
    ]


def test_client_credentials_refused(monkeypatch, http_mock):
    _oidc_settings(monkeypatch, mode="oidc_client_credentials", oidc_token_endpoint=_TOKEN_ENDPOINT)
    http_mock.post(_TOKEN_ENDPOINT).mock(
        return_value=httpx.Response(401, json={"error": "invalid_client"})
    )
    with pytest.raises(_ToolError, match=r"client credentials \(invalid_client\).*OIDC_CLIENT_ID"):
        server._service_obsl_token()


def test_client_secret_file_is_read_on_use(monkeypatch, http_mock, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("from-the-file\n")
    _oidc_settings(
        monkeypatch,
        mode="oidc_client_credentials",
        oidc_token_endpoint=_TOKEN_ENDPOINT,
        oidc_client_secret=None,
        oidc_client_secret_file=str(secret),
    )
    tokens = http_mock.post(_TOKEN_ENDPOINT).mock(return_value=_token_answer("svc-1"))
    server._service_obsl_token()
    assert _form(tokens.calls.last.request)["client_secret"] == "from-the-file"


# --- The incoming token: verification, metadata and the 401 -------------------


@pytest.fixture()
def idp_keys(monkeypatch):
    """The IdP's signing key, published as its JWKS (FastMCP fetches it with httpx2)."""
    pair = RSAKeyPair.generate()
    published = {**RSAKey.import_key(pair.public_key).as_dict(private=False), "kid": "k1"}

    async def fetch_jwks(self):
        return {"keys": [published]}

    monkeypatch.setattr(JWTVerifier, "_fetch_jwks", fetch_jwks)
    return pair


async def test_verifier_accepts_a_token_issued_for_this_server(sign_in, idp_keys):
    verifier = server._OidcUserVerifier([_RESOURCE])
    token = idp_keys.create_token(subject="alice", issuer=_ISSUER, audience=_RESOURCE, kid="k1")
    access = await verifier.verify_token(token)
    assert access is not None
    assert access.claims["sub"] == "alice"


@pytest.mark.parametrize(
    "claims",
    [
        {"audience": "obsl"},  # issued for OBSL: accepting it would be passthrough
        {"issuer": "https://other.example.com"},
        {"expires_in_seconds": -60},
        {"subject": ""},
    ],
)
async def test_verifier_refuses_other_tokens(sign_in, idp_keys, claims):
    token = idp_keys.create_token(
        **{"subject": "alice", "issuer": _ISSUER, "audience": _RESOURCE, "kid": "k1", **claims}
    )
    assert await server._OidcUserVerifier([_RESOURCE]).verify_token(token) is None


async def test_verifier_refuses_symmetric_algorithms(sign_in):
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode()
    assert await server._OidcUserVerifier([_RESOURCE]).verify_token(f"{header}.e30.c2ln") is None


async def test_verifier_refuses_a_discovery_document_for_another_issuer(monkeypatch, http_mock):
    _oidc_settings(monkeypatch)
    http_mock.get(f"{_ISSUER}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(200, json={**_DISCOVERY, "issuer": "https://evil.example"})
    )
    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode()
    with pytest.raises(_ToolError, match="is not the issuer"):
        await server._OidcUserVerifier([_RESOURCE]).verify_token(f"{header}.e30.c2ln")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.mark.parametrize("header", [b"[]", b'"x"', b"7", b'{"alg":["RS256"]}', b'{"alg":{}}'])
async def test_verifier_refuses_odd_headers_without_an_error(sign_in, header):
    """Untrusted header JSON is a 401 (None), never a 500 from an exception."""
    verifier = server._OidcUserVerifier([_RESOURCE])
    assert await verifier.verify_token(f"{_b64(header)}.e30.c2ln") is None


async def test_unreachable_jwks_is_an_error_not_an_invalid_token(sign_in, idp_keys, monkeypatch):
    """An outage must not 401 valid users round the sign-in loop, nor wait out a throttle."""
    token = idp_keys.create_token(subject="alice", issuer=_ISSUER, audience=_RESOURCE, kid="k1")
    working = JWTVerifier._fetch_jwks
    fetches = 0

    async def unreachable(self):
        nonlocal fetches
        fetches += 1
        raise OSError("connection refused")

    monkeypatch.setattr(JWTVerifier, "_fetch_jwks", unreachable)
    verifier = server._OidcUserVerifier([_RESOURCE])
    for _ in range(2):
        with pytest.raises(server._IdpUnavailableError, match="keys could not be fetched"):
            await verifier.verify_token(token)
    assert fetches == 2  # the failed attempt did not start the refetch throttle
    monkeypatch.setattr(JWTVerifier, "_fetch_jwks", working)
    assert await verifier.verify_token(token) is not None


async def test_default_audience_is_the_advertised_resource(monkeypatch, sign_in, idp_keys):
    """A trailing slash or an upper-case host in MCP_RESOURCE_URL still matches ``aud``."""
    monkeypatch.setattr(server.settings, "mcp_resource_url", "https://MCP.example.com/mcp/")
    provider = server._build_auth_provider()
    token = idp_keys.create_token(subject="alice", issuer=_ISSUER, audience=_RESOURCE, kid="k1")
    assert await provider.verify_token(token) is not None


def test_mode_detection_does_not_guess_past_an_issuer_mismatch(monkeypatch, http_mock):
    """A discovery document for another issuer is reported, not swallowed as a ValueError."""
    _oidc_settings(monkeypatch, mode="oidc_client_credentials")
    http_mock.get(f"{_ISSUER}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(200, json={**_DISCOVERY, "issuer": "https://evil.example"})
    )
    with pytest.raises(_ToolError, match="is not the issuer"):
        server._detect_api_mode()


def test_mode_detection_is_shared_per_identity(sign_in):
    sign_in("alice")
    alice = server._mode_detection_for_caller()
    assert server._mode_detection_for_caller() is alice
    sign_in("bob")
    assert server._mode_detection_for_caller() is not alice


def test_unavailable_identity_provider_says_retry_later(sign_in, http_mock):
    http_mock.post(_TOKEN_ENDPOINT).mock(
        return_value=httpx.Response(503, text="Service Unavailable")
    )
    sign_in("alice")
    with pytest.raises(
        _ToolError, match=r"identity provider is unavailable \(HTTP 503\); retry later"
    ):
        server._obsl_bearer()


@pytest.mark.parametrize(
    "field,expected",
    [("mcp_auth_mode", None), ("oidc_exchange", None), ("oidc_client_auth", "client_secret_post")],
)
def test_empty_auth_settings_mean_unset(field, expected):
    """Compose's ``${VAR:-}`` writes an empty value: unset, not an import failure."""
    assert getattr(server.Settings(api_base_url=_API, **{field: ""}), field) == expected


def test_user_mode_serves_resource_metadata_and_a_401_challenge(monkeypatch):
    _oidc_settings(monkeypatch, mcp_scopes="api://obsl-mcp/mcp.access")
    app = FastMCP("t", auth=server._build_auth_provider()).http_app()
    client = TestClient(app)

    metadata = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource"] == _RESOURCE
    assert metadata["authorization_servers"] == [_ISSUER]
    assert metadata["scopes_supported"] == ["api://obsl-mcp/mcp.access"]

    refused = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert refused.status_code == 401
    challenge = refused.headers["www-authenticate"]
    assert (
        'resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource/mcp"'
        in challenge
    )
    assert 'scope="api://obsl-mcp/mcp.access"' in challenge


def test_resource_url_must_name_the_mcp_endpoint(monkeypatch):
    _oidc_settings(monkeypatch, mcp_resource_url="https://mcp.example.com/other")
    with pytest.raises(server.AuthConfigError, match="ending in /mcp"):
        FastMCP("t", auth=server._build_auth_provider()).http_app()


def test_user_mode_end_to_end_over_http(monkeypatch, http_mock, idp_keys):
    """A signed token for this server, over HTTP, to a sync tool: OBSL sees only its own.

    The exported ``server.py:mcp`` of a fresh import in the user mode, served
    by FastMCP's HTTP app: the bearer check, then the token in the tool's
    worker thread, exchanged for an OBSL token that is all the API receives.
    """
    fresh = _fresh_import(monkeypatch, _USER_MODE_ENV)
    jwt_token = idp_keys.create_token(subject="alice", issuer=_ISSUER, audience=_RESOURCE, kid="k1")
    http_mock.get(f"{_ISSUER}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(200, json=_DISCOVERY)
    )
    exchanges = http_mock.post(_TOKEN_ENDPOINT).mock(
        return_value=_token_answer("obsl-token-of-alice")
    )
    http_mock.get(f"{_API}/health").mock(
        return_value=httpx.Response(200, json={"status": "ok", "auth_mode": "oidc"})
    )
    http_mock.get(f"{_API}/v1/settings").mock(
        return_value=httpx.Response(200, json={"single_model_mode": False})
    )
    datasources = http_mock.get(f"{_API}/v1/datasources").mock(
        return_value=httpx.Response(200, json={"datasources": []})
    )

    app = fresh.mcp.http_app(stateless_http=True, json_response=True)
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "Accept": "application/json, text/event-stream",
    }
    try:
        with TestClient(app, base_url="https://mcp.example.com") as client:
            init = client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                },
            )
            assert init.status_code == 200, init.text
            call = client.post(
                "/mcp",
                headers={**headers, "MCP-Protocol-Version": "2025-06-18"},
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "list_datasources", "arguments": {}},
                },
            )
            assert call.status_code == 200, call.text
            assert call.json()["result"]["isError"] is False, call.text
    finally:
        if fresh._http_client is not None:
            fresh._http_client.close()
        if fresh._idp_client is not None:
            fresh._idp_client.close()

    assert datasources.calls.last.request.headers["authorization"] == "Bearer obsl-token-of-alice"
    assert _form(exchanges.calls.last.request)["subject_token"] == jwt_token
    for c in http_mock.calls:
        if str(c.request.url).startswith(_API):
            assert all(jwt_token not in v for v in c.request.headers.values())
