# Changelog

All notable changes to OrionBelt Semantic Layer MCP are documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

## [3.4.1] - 2026-12-29

Tracks OrionBelt Semantic Layer API **v3.4.x**. No tool changes.

### Fixed

- **The `write_query` guide no longer suggests `icontains` for a value whose
  case is unsure.** It is a substring search, so `icontains 'paid'` also returns
  `Unpaid`. The guide now says to use `ilike` with the whole value, its
  wildcards escaped, and keeps `icontains` for searching inside text.

## [3.4.0] - 2026-12-29

Tracks OrionBelt Semantic Layer API **v3.4.x**, which runs queries on Oracle,
adds case-insensitive filter operators, and refuses function arguments the
engines answer differently. No tool or parameter changes: the endpoints and
responses this server wraps are the same as in 3.3. The guides describe what is
new, and the server starts only against a 3.4 API.

### Upgrading from 3.3

- **Deploy the API 3.4 first.** An MCP 3.4.0 refuses a 3.3 API, as every minor
  before it did (`Incompatible API version: MCP server v3.4.0 requires API
  v3.4.x — found v3.3.1`).
- **Nothing to change in this server's configuration.**
- **Some models and queries behave differently on the API 3.4**, whatever client
  sends them: on MySQL `contains`, `starts_with`, `ends_with`, `like` and regex
  filters match case; on Snowflake a regex finds its pattern anywhere in the
  value; and a model with an argument such as `round(x, 2.0)` no longer loads.
  See the API's
  [3.4.0 release notes](https://github.com/ralforion/orionbelt-semantic-layer/releases/tag/v3.4.0).

### Added

- **The guides know what API 3.4 adds.**
  - `write_query` lists the `icontains`, `istarts_with` and `iends_with` filter
    operators, says which string operators match case and which take a pattern,
    that a regex finds its pattern anywhere in the value and may not be empty,
    that a raw query's columns on BigQuery are named `Events__Event`, and that
    raw rows follow `repeatedDSTHour`.
  - `debug_validation` documents `INVALID_FUNCTION_ARGUMENT`,
    `EXPRESSION_TOO_LARGE` and `AMBIGUOUS_JOIN_PATH`, and that a failed sign-in
    is `DATASOURCE_UNAVAILABLE`, not a missing table.
  - `get_function_catalog` names `INVALID_FUNCTION_ARGUMENT`.

### Changed

- **The README says `oracle` runs queries.** Since API 3.4 a model on Oracle
  Database 23ai or later is queried like any other; before, it only compiled.
- **Dependencies:** pyarrow 27.0.0 (the allowed range is now `>=16.0,<28.0`) and
  fastmcp 4.2.11. (#180, #181)

## [3.3.1] - 2026-12-08

Tracks OrionBelt Semantic Layer API **v3.3.1**. No tool changes: the API's
REST surface is the same as in 3.3.0, and an MCP 3.3.0 serves a 3.3.1 API too.

### Changed

- **The `oracle` dialect is in the README.** API 3.3.1 adds an Oracle dialect
  (Oracle Database 23ai and later) that compiles queries but cannot run them
  yet. `list_dialects` and `defaultDialect` take it from the API as they are;
  the README's list of dialects now names it, and `mysql`, which it had left out.
- **The `DECLARED_TYPE_NOT_APPLIED` guide says when else it is raised.** Since
  API 3.3.1 it also names any column declared a number, date, timestamp or
  boolean that arrives as text, on a cached result too.

### Fixed

- **`execute_query` reads a Postgres NUMERIC the same either way.** API 3.3.1
  sends a NUMERIC with a width as an Arrow decimal, where 2.27.0 to 3.3.0 sent
  it as text. The rows were already the same for both; a new test checks it.

## [3.3.0] - 2026-12-07

Tracks OrionBelt Semantic Layer API **v3.3.x**, which puts each query in one
time zone written into its SQL, and adds perspectives, fiscal years,
`settings.repeatedDSTHour` and a Databricks metric view's measure named by its
column. The tools and guides describe all four, `execute_query` shows its
timestamps as the API 3.3 does, and the server starts only against a 3.3 API.

### Upgrading from 3.2

- **Deploy the API 3.3 first.** An MCP 3.3.0 refuses a 3.2 API, as every minor
  before it did (`Incompatible API version: MCP server v3.3.0 requires API
  v3.3.x — found v3.2.0`).
- **Nothing to change in the configuration.**
- **`execute_query`'s `timezone` changes the SQL now**, over the model's
  `queryTimezone`, and must be an IANA zone name (`Europe/Berlin`): the API
  refuses an offset such as `+02:00`.
- **Not wrapped in this release:** the API's `?perspective=` on its listings,
  `GET .../perspectives`, a session's perspective, the gap log
  (`GET .../gaps`), and a curated model's extensions (`inherits_curated`, and
  `inherits` on the one-shot batch). `describe_model` lists a model's
  perspectives from its schema, and a query names its own in `query_json`.

### Added

- **The tools and guides know the OBML the API added since 3.2.0: perspectives,
  fiscal years, `repeatedDSTHour` and a metric view's measure column.**
  - `describe_model` lists the model's perspectives (name, description and
    members) under PERSPECTIVES, shows `fiscalYearStartMonth` and
    `repeatedDSTHour` under SETTINGS, and shows a measure with `aggregation:
    measure` with the metric view's measure column it reads.
  - The `write_query` guide and `execute_query`'s description cover a query's
    `"perspective"`, the `fiscal_quarter` and `fiscal_year` grains, fiscal
    `relative` filters (`{unit: fiscal_year, count: 1, calendar: true}`) and
    `'FY2027'` / `'FY2027-Q1'` literals, fiscal `grainToDate` and
    period-over-period, how `repeatedDSTHour: separate` groups the hour the
    clocks go back over, and what a query over a metric view's measure may
    combine.
  - `debug_validation` documents `NOT_IN_PERSPECTIVE`, `UNKNOWN_PERSPECTIVE`,
    `UNKNOWN_PERSPECTIVE_MEMBER`, `INVALID_PERSPECTIVE_NAME`,
    `EMPTY_PERSPECTIVE`, `PERSPECTIVE_PARSE_ERROR`, `INVALID_MEASURE_COLUMN` and
    `INCOMPATIBLE_COMBINATION`, the fiscal grains, and the fiscal quarter a
    column of calendar quarters cannot answer. A measure with
    `aggregation: measure` and more than one column, or with `expression`,
    `filters`, `total` or `defaultValue`, is `MEASURE_PARSE_ERROR`;
    `INVALID_MEASURE_COLUMN` is for a computed or nested column.
  - `get_obml_reference`, `load_model` and the `obml://reference` resource name
    perspectives and the settings.

### Changed

- **`execute_query`'s `timezone` is the zone the query is compiled in.** The API
  now writes it into the SQL, over the model's `queryTimezone`, where it used to
  only label the result, with `queryTimezone` winning. The description and the
  `write_query` guide say so, and `describe_model` marks
  `overrideDatabaseTimezone` as deprecated and without effect.
- **A timestamp in `execute_query`'s rows is shown in the result's zone, as the
  API 3.3 shows it.** The rows are rebuilt from the API's Arrow frame, and a
  zone-aware column there may be labelled with another zone than the result's:
  UTC, or a driver's session zone (Snowflake's `TIMESTAMP_TZ`). Its moments
  were written in that zone (`2024-03-31T22:30:00Z`); they are now converted to
  the result's (`2024-04-01T00:30:00+02:00`), as the API's own JSON converts
  them since 3.3. A naive timestamp still takes the result's zone as its own.
  The expected cells in the new test are API 3.3.0's own; the recorded
  fixtures, whose columns DuckDB labels with the result's zone, read the same
  under 3.3.0.

### Fixed

- **The trademark notice says where OrionBelt is registered and who owns it.**
  The README called OrionBelt "a registered trademark of RALFORION d.o.o.", but
  the mark is registered in the European Union only (EUTM 019338987), and the
  register lists two owners. The notice now says both, and it is the only place
  that shows the registration mark: the README's heading, tagline, badge, alt
  texts, diagram and running text drop it. (#171)

## [3.2.0] - 2026-11-26

Tracks OrionBelt Semantic Layer API **v3.2.x**, which signs users in through an
OpenID Connect provider, gives each session to its creator, names a scope on
every endpoint, issues BI tokens, and runs a data source's queries as the
signed-in user. The MCP can now act as that user, and it starts only against a
3.2 API.

### Upgrading from 3.1

- **Deploy the API 3.2 first.** An MCP 3.2.0 refuses a 3.1 API, as every minor
  before it did (`Incompatible API version: MCP server v3.2.0 requires API
  v3.2.x — found v3.1.1`).
- **Nothing to change in the configuration.** With `MCP_AUTH_MODE` unset the
  server sends what it sent before: `API_KEY` when it is set, nothing
  otherwise. The new modes are opt-in.
- **ChatGPT connects through this server.** The API 3.2 removed its Custom GPT
  integration; add this server to ChatGPT as a custom MCP server by its HTTPS
  address instead (see [Hosted MCP Server](README.md#hosted-mcp-server)).
- The API's new endpoints, `/v1/auth/tokens` (BI tokens) and
  `GET /v1/auth/status` (an admin's view of the setup), are not tools: a person
  creates a BI token on the API's `/tokens` page, not through an assistant.

### Added

- **`MCP_AUTH_MODE`**: `none`, `api_key`, `oidc_client_credentials` or
  `oidc_user`. Unset, it is `api_key` when `API_KEY` is set and `none`
  otherwise, so existing deployments are unchanged.
- **User mode (`oidc_user`)**: over HTTP the server is an OAuth resource server.
  It serves RFC 9728 metadata at `/.well-known/oauth-protected-resource/mcp`,
  answers a missing or invalid token with a 401 challenge, and accepts only
  tokens issued for itself (signature, issuer, audience, `exp`, `sub`). It
  exchanges each one for an OBSL token for the same user: Entra on-behalf-of,
  or RFC 8693 token exchange for Okta, Keycloak and others. The OBSL token is
  cached per user until a minute before it expires, and only for the sign-in it
  came from, so signing in again (after an MFA challenge, say) is exchanged
  anew. An outage at the IdP (a 5xx, `temporarily_unavailable`,
  `server_error`) says to retry later rather than sign in again. The incoming token is never
  sent to the API. Settings: `MCP_RESOURCE_URL`, `MCP_AUDIENCE`, `MCP_SCOPES`,
  `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET[_FILE]`,
  `OIDC_CLIENT_AUTH`, `OIDC_EXCHANGE`, `OBSL_SCOPE`, `OBSL_AUDIENCE`.
- **`oidc_client_credentials`**: a client-credentials token from the IdP, cached
  and renewed 30 s before it expires, as one service identity. An OBSL token
  the API refuses as `invalid_token` (revoked, clock skew) is replaced once by
  a fresh one, in either oidc mode.
- **A BI token as `API_KEY`**: OBSL runs as its owner, and with a warehouse
  sign-in also on data sources that log in as the user. This is how a local
  stdio server acts as you.
- **Readable errors for the new API codes**:
  - `SIGN_IN_REQUIRED`
  - `BI_TOKEN_SIGN_IN_ENDED`
  - an expired or revoked BI token
  - `DATA_SOURCE_SIGN_IN_INTERACTION_REQUIRED`
  - `DATA_SOURCE_SIGN_IN_REFUSED`
  - `DATA_SOURCE_SIGN_IN_UNAVAILABLE`
  - `AUTH_INSUFFICIENT_SCOPE`, which names the scope

  Each says what to do, tailored to the auth mode. None contains a credential.

### Changed

- **An API session and loaded models per identity**: the user mode keeps one
  per signed-in user, since the API gives a session only to its creator. One
  user's loaded model no longer flips another user's tool surface. The service
  modes keep a single shared identity as before.
- **A refused credential on `/v1/settings`** (401/403) is now reported as an
  error, and detection runs again on the next request. Before, the server
  silently assumed multi-model mode with execution off for its whole life. On
  stdio the server exits instead.
- **The user mode on stdio** is refused at startup: stdio has no sign-in, so
  use a BI token there instead.
- **`fastmcp>=4.2.3`**, the release whose auth provider API this uses.

## [3.1.0] - 2026-11-17

Tracks OrionBelt Semantic Layer API **v3.1.x**, which inspects a data source's
catalog, reads a sample of the rows in online validation, and carries
`federation` and the cache TTL fields in its Arrow results. The MCP starts only
against a 3.1 API.

### Upgrading from 3.0

The API changes some answers a 3.0 client got, and the MCP passes them through
unchanged:

- A measure over two facts, such as `SUM(orders.amount - returns.amount)`,
  counts a fact with no rows as 0, so a customer with orders and no returns
  adds its orders. `AVG`, `MIN` and `MAX` include anchor rows with only one of
  the facts.
- On Databricks, `date_diff` over timestamps counts the boundaries crossed, as
  on the other engines (23:00 to 01:00 the next morning is 1 day, not 0).
- `export_model_to_osi` writes Apache Ossie `version: "0.3.0.dev0"`, with
  `nonportable_extensions` (whose `data` is an object) where it wrote
  `custom_extensions`.
- A DuckDB data source reads only its own database unless the API lists more
  in `DUCKDB_ALLOWED_PATHS`, and its memory limit is half the memory.

### Added

- **`list_datasource_schemas`** (wraps `GET /v1/datasources/{name}/schemas`,
  API 3.1): the schemas a data source holds, read from its catalog, without the
  engine's own (a database on MySQL and ClickHouse, a dataset on BigQuery).
- **`inspect_datasource_schema`** (wraps
  `GET /v1/datasources/{name}/schemas/{schema}/tables`, API 3.1): a schema's
  tables and views, each with its columns (engine type, position, nullability,
  comment), primary key and foreign keys, and with `view_definitions=True` each
  view's SQL; `tables` narrows it, `views=False` leaves views out, and
  `names_only=True` lists names and column counts for a first look at a large
  schema. A table name asked for and not returned is reported as not found.
  Both are design-only tools beside `list_datasources`, for writing a model's
  data objects and joins from an existing database. They connect to the
  database, so like `execute_query` they are hidden when the API runs without
  `QUERY_EXECUTE=true`, and are marked open-world. Tool counts: 29
  single-model / 33 multi-model.
- `validate_model(sample=...)`: also reads a sample of each data object's rows,
  for what only a value shows: `DATASOURCE_SAMPLE_FAILED` and
  `DATASOURCE_SAMPLE_ALL_NULL` (warnings). It implies `online`. A row count
  (`1000`) reads that many rows and has no upper bound; a percent (`"1%"`)
  returns at most 1000 rows but may scan many more to find them, up to the
  whole table.
- The `debug_validation` prompt lists the new online-check codes,
  `DATASOURCE_EXPRESSION_FAILED` (a computed column's expression the database
  rejects) and `DATASOURCE_UNNEST_FAILED` (a `nestedIn` column that is no
  array), the two sample codes, and the `DIMENSION_NOT_APPLIED` query warning
  (a fact that cannot reach a query dimension). The `write_query` prompt says
  `current_timestamp()` and `current_time()` count "now" in the model's
  `queryTimezone`.
- Test fixture `federated_agg`: a query across two DuckDB data sources,
  recorded from a 3.1 API, whose `federation` lists both legs.

### Changed

- `execute_query` fetches results from the API as its Arrow frame
  (`format=arrow`) and builds the JSON response itself, so turning rows into
  JSON is this server's work instead of the shared API's. On a result-cache
  hit the API sends the stored bytes without decoding them, and the frame is
  several times smaller than the JSON on the wire. The tool's output does not
  change: cells are converted exactly as the API's JSON converts them, and
  frames recorded from a real API are tested against its JSON for the same
  query. `format_values` and `output_format="tsv"` are still rendered by the API.
- Nanosecond timestamps, times and durations keep all nine fraction digits
  (`2025-01-02T03:04:05.123456789`). A timestamp reads as the API's JSON writes
  it; a time or duration keeps Python's text plus the digits below the microsecond.
  Inside a list, struct or map they read as the API's JSON writes the cell
  (`[Timestamp('2025-01-02 03:04:05.123456789')]`). A union or
  dictionary-encoded column holding one reads as the value it stands for,
  at any depth.
- New runtime dependencies `pyarrow` and `tzdata` (both Apache-2.0); the
  Docker image grows by about 150 MB.
- `execute_query` output again carries `federation` and `ttl_seconds` /
  `ttl_source` / `ttl_limiting_table`: the 3.1 API's Arrow envelope has them.
  The recorded frames come from a 3.1 API, and the tests now require every
  field of the API's JSON response, in its order.
- The online check reads each data object as a compiled query reads it (API
  3.1): computed columns' expressions and nested data objects' fields are now
  checked too, where only plain columns were.

### Fixed

- `execute_query` rejects an `output_format` other than `json` or `tsv`.
  Before, it was forwarded to the API and an unexpected reply failed as invalid JSON.
- A validation finding prints a long driver error once. API 3.1's
  `DATASOURCE_*` codes carry it in the message and again in `context.error`,
  which doubled the report's length.
- **The HTTP transport enforces the API version gate.** The server serves only
  an API of its own `major.minor`, but only stdio checked it, at startup:
  over HTTP (Cloud Run), which defers its setup to the first request, an MCP
  3.1 served an API 3.0. Now every request but the handshake is refused with
  an MCP error naming both versions (`Incompatible API version: MCP server
  v3.1.0 requires API v3.1.x — found v3.0.0`) until the API matches, and an
  API that does not answer is refused the same way instead of being taken for
  multi-model mode for the life of the server. On both transports a request
  checks again once the last pass is over a minute old, so an API redeployed
  to another minor under a running server is refused as well; once it
  matches again, requests are served without a restart. The gate holds for
  the exported `server.py:mcp` (Prefect Horizon, `fastmcp run`) too, which
  never runs `main()`: the middleware is installed at import, where that
  entrypoint also lacked the phase filter, and its stdio lifespan detected
  the mode with no version check. The check and the mode detection run in a
  worker thread, one for all the requests waiting on it, so a slow API holds
  up no other request.

## [3.0.0] - 2026-11-11

Tracks OrionBelt Semantic Layer API **v3.0.x**, which brings federated queries:
a model's data objects can live in different databases, and a query reading
several is answered across them. The MCP starts only against a 3.0 API.

### Upgrading from 2.36

The API changes some answers a 2.36 client got, and the MCP passes them
through unchanged:

- A query returns its measures in the order it selects them. Before, measures
  of independent facts came back grouped by fact, metrics over them after the
  rest, and measures with a `filterContext` last. A client reading columns by
  position, or sorting by position (`"field": "3"`), now gets the select's order.
- Window metrics (rank, row number, ntile, lag, lead, first and last value) put
  NULL last, ranked up or down, on every engine.
- A model with a `queryTimezone` counts "today" in that zone, for
  `current_date()` and every `relative` filter, and labels result timestamps
  with it; `execute_query`'s `timezone` no longer overrides that label.

### Added

- **`list_datasources`** (wraps `GET /v1/datasources`, API 3.0): the configured
  data sources a model can run on, with name, dialect, description and the
  database, catalog, schema or project each reads, never a host or credential.
  Design-only tool beside `list_dialects`, for writing
  `settings.defaultDataSource` or a data object's `dataSource`. Not gated on
  `query_execute`: the API answers it either way. Tool counts: 27 single-model /
  31 multi-model.
- **`load_model(datasource=...)`**: runs the model's queries on a configured
  data source, replacing its `settings.defaultDataSource`. The same model loaded
  with another data source is another model, with its own `model_id`. OBML
  source only; the OSI upload takes none, and combining it with `osi_yaml` is
  refused.
- `describe_model` shows the data source a data object names (`dataSource`),
  and `defaultDataSource` in its SETTINGS block.
- `get_lineage` names the data source of each data object (`[source: …]`), so
  the lineage of a query across data sources shows which table comes from where.

### Changed

- **A refused query or model now tells the agent how to repair it.** API 3.0
  returns a `hint`, did-you-mean `suggestions`, structured `context` and the
  `path` for every compile refusal (`execute_query`, `search_values`,
  `evaluate_rule(s)`, `get_lineage` of a query) and every model-load error. The tool error rendered each nested error as
  `CODE: message` only and dropped all four. Each error is now one line with all
  of them, under its header (`Query resolution failed`, `Query fanout
  detected`, `Invalid OBML model`). A model-load error's one-line `message`,
  which repeats every error, is no longer printed beside the list.
- The `write_query` and `debug_validation` prompts cover API 3.0: queries across
  data sources (the `federation` block, `FEDERATION_*` refusals,
  `FEDERATION_LEG_TOO_LARGE`, `FEDERATION_BUSY`), the measures' column order,
  NULL ordering in window metrics, `queryTimezone` over `timezone`, how to
  correct a refused query from its hint and suggestions, the stable fanout codes
  (`FANOUT`, `NESTED_FANOUT`, `GRAIN_DEDUP_UNSUPPORTED`,
  `ANCHOR_NOT_CONFORMABLE`, `ANCHORED_FILTER_NOT_SUPPORTED`), and
  `DATA_SOURCE_UNAVAILABLE` with its `context.reason`.
- `validate_model`'s `online` probe defaults to the dialect of the model's
  `settings.defaultDataSource`, then `DB_VENDOR` (docstrings updated).
- `execute_query` and `run_batch` return the API's JSON as before, so the new
  `federation` block and the batch error's `context`, `suggestions` and
  `errors` reach the agent with no change here. The OBML and query JSON
  schemas, which document `dataSource` and `defaultDataSource`, are served by
  the API.

## [2.36.0] - 2026-10-26

Tracks OrionBelt Semantic Layer API **v2.36.x**.

### Added

- **`search_values` — dimension-value search** (wraps `POST /v1/values` and
  `POST /v1/sessions/{id}/models/{mid}/values`, API 2.36). Grounds a filter
  value before it is written: an agent filtering `Country = 'Germany'` cannot
  know whether the column holds `Germany`, `DE` or `GERMANY`, and a wrong guess
  returns no rows rather than an error. With `search`, matches ranked exact,
  prefix, contains, then fuzzy; without, the values listed, or a date/number
  dimension's minimum and maximum. Optional `where_json` filters, `limit` and
  `dialect`. Run-time tool, gated on `query_execute` like `execute_query`, since
  each step is an executed query. Tool counts: 26 single-model / 30 multi-model.
- `describe_model` flags a dimension declaring `valueSearch: false`.

### Fixed

- A 403 carrying a non-`AUTH_*` code (`VALUE_SEARCH_DISABLED` on a
  `valueSearch: false` dimension) is reported as the API refusing the request,
  with its code, instead of "API authentication failed" with advice to set
  `API_KEY`. Auth 403s, and 403s without a code, are reported as before.

### Changed

- The `write_query` and `debug_validation` prompts cover the API
  2.36 query and metric features: calendar-aligned `relative` filters
  (`calendar`, `toDate`, the `quarter` unit), period literals in date filters
  (`'2025-Q1'`), `orderBy` on an unselected measure or metric
  (`ORDER_BY_COMBINATION_NOT_SUPPORTED`), dimension-only queries returning the
  combinations of every data object joining the dimensions, window metrics with
  `frame` (`WINDOW_FRAME_NOT_SUPPORTED`), cumulative `windowSpan`
  (`WINDOW_SPAN_NOT_SUPPORTED`), `extract('day_of_week', x)`, and the
  `VALUE_SEARCH_*` errors. The OBML and query JSON schemas and the function
  catalog are served by the API, so they need no change here.

## [2.35.1] - 2026-10-24

Security patch release. Tracks OrionBelt Semantic Layer API **v2.35.x**; no tool
changes.

### Security

- `certifi` 2026.2.25 → 2026.10.19 — removes the emSign root CAs whose
  intermediate CA keys were compromised (critical).
- `fastmcp` / `fastmcp-slim` 4.1.0 → 4.1.2 — fixes component authorization being
  skipped on direct calls after a transform, and M2M OAuth providers built
  without issuer binding, which let the client secret be redirected to an
  attacker-advertised authorization server.
- `opentelemetry-api` 1.39.1 → 1.45.1 — bounds `tracestate` parsing.

### Changed

- Dependencies: `openapi-pydantic` 0.5.1 → 0.6.0 (via fastmcp); `importlib-metadata`
  and `zipp` are no longer installed. `THIRD_PARTY_NOTICES.md` regenerated.
- `scripts/release.sh` puts the version's CHANGELOG entry at the top of the
  GitHub release notes, above the commit list, and refuses an empty entry.
  Commit subjects alone ("bump to X.Y.Z") said nothing about what changed.

## [2.35.0] - 2026-10-24

Tracks OrionBelt Semantic Layer API **v2.35.x**. No tools added or removed. The
REST surface changed only in two schema fields, and `query_json` is passed
through, so `fill`, reaggregate metrics and the new aggregations work as soon as
the API supports them.

### Added

- `describe_model` shows a reaggregate metric as `type: reaggregate, measure: …`
  (it read `expr: None`), marks a static filter declared `enforce: always`, and
  shows a column's held `grain` beside its name — the two `SchemaResponse`
  fields API 2.35 added.
- `write_query` prompt and the `execute_query` docstring document `fill: true`
  (every period of the time dimension), reaggregate and window metrics, the
  period semantics of a `where` on a time-grained dimension, and the refusal of
  a field selected twice.
- `debug_validation` documents the 2.35 codes: the `REAGGREGATE_*` family,
  `FILL_*`, `GRAIN_FINER_THAN_DECLARED`, `INVALID_TIME_GRAIN`,
  `AGGREGATE_IN_COLUMN_EXPRESSION`, `INEXACT_DECIMAL_VALUE`,
  `CUMULATIVE_MEASURE_ONLY` / `WINDOW_MEASURE_ONLY`, `DUPLICATE_DIMENSION` /
  `DUPLICATE_MEASURE`, `UNREACHABLE_FILTER_OBJECT`, `STATIC_FILTER_UNREACHABLE`,
  `FILTER_ADMITS_ROWS_WITHOUT`, `SUBQUERY_FILTER_OBJECT_NOT_JOINABLE`, and the
  `FILTER_NOT_APPLIED`, `STATIC_FILTER_NOT_APPLIED` and `FAN_TRAP_RISK`
  warnings.

### Changed

- fastmcp 4.1.0. HTTP sessions now expire after the MCP SDK's 30-minute idle
  default instead of never.

### Fixed

- `write_query` sent doubled braces to the client — `{{[US Revenue]}}`,
  `{{"select": …}}` — because the text is filled with `str.replace`, not
  `str.format`. The examples are valid OBML and JSON again.
- `debug_validation` no longer claims a cross-fact `SUM` reads the same under
  every anchor; that holds for a product only (API #605).
- The third-party notice check follows the version uv pins on each lock edge,
  so a package locked at two versions by Python marker (beartype, since
  fastmcp 4.1 supports 3.15) is credited at the one the image installs.

## [2.34.0] - 2026-10-08

Tracks OrionBelt Semantic Layer API **v2.34.x**. No tools added or removed; the
REST surface is unchanged and `query_json` is passed through, so the new query
features work as soon as the API supports them.

### Added

- `write_query` prompt documents the new `asOf` query field (cumulative metrics
  evaluated as of one period when their time dimension is not selected), the
  `ilike` / `notilike` filter operators, and the corrected cumulative
  semantics: per-group partitioning, calendar-period rolling windows, and a
  time filter that no longer cuts the look-back.
- `debug_validation` documents the `NON_ADDITIVE_CUMULATIVE_SUM` warning and the
  narrowed `CUMULATIVE_TIME_DIMENSION_NOT_IN_SELECT` error.

### Changed

- `query_model_graph_by_sparql` is now `openWorldHint: false` and `run_batch` is
  now `destructiveHint: false`. Both were conservative while MCP 2.33.x could
  still run against API 2.33.0; the compatibility gate now requires API 2.34,
  which rejects SPARQL `SERVICE` / `FROM` and no longer evicts a model a batch
  only reused.

## [2.33.1] - 2026-10-02

Tracks OrionBelt Semantic Layer API **v2.33.x**. No tools added or removed.

### Added

- Every tool now carries a `title` and MCP tool annotations, so hosts can skip
  approval prompts for read-only calls. All tools are `readOnlyHint: true`
  except `load_model`, `remove_model` and `run_batch`. `remove_model` and
  `run_batch` are `destructiveHint: true`: the API's batch cleanup also evicts a
  model it reused via dedup. `openWorldHint: true` marks the tools that reach
  past the API — `execute_query`, `evaluate_rule`, `evaluate_rules` and
  `run_batch` (the warehouse), `validate_model` (`online` probes the
  datasource) and `query_model_graph_by_sparql` (a `SERVICE` clause contacts
  remote endpoints). The hints are advisory; access control is unchanged.

## [2.33.0] - 2026-10-02

Tracks OrionBelt Semantic Layer API **v2.33.x**. No tools added or changed: the
compatibility gate needs a matching `major.minor`, so this release only moves
the version.

API 2.33 caches compiled queries by default, so a repeated `compile_query`,
`execute_query` or `run_batch` skips the compiler; the responses are unchanged.
Its new `GET /v1/cache/compilation` and `POST /v1/cache/compilation/clear` are
operational endpoints and, like the result cache's, are not wrapped as tools.

## [2.32.0] - 2026-09-26

Tracks OrionBelt Semantic Layer API **v2.32.x**. One tool added.

### Added

- **`get_lineage`: lineage of an artefact or a query, down to the tables.** API
  2.32 serves lineage per artefact type (`GET /v1/{dimensions,measures,metrics,rules}/{name}/lineage`)
  and per query (`POST /v1/query/lineage`), with session-scoped forms. One tool
  covers all five: pass `name` for a dimension, measure, metric or business
  rule, or `query_json` for a whole query (with the joins the planner chose,
  their `pathName`, and the `union` node of a multi-fact query). `kind` is
  optional: without it every kind is tried, and a name two kinds share (a rule
  named like a measure) returns both. `output_format` is `text` (nodes by kind,
  then edges), `mermaid`, `turtle` (`prov:wasDerivedFrom` over the OBSL graph's
  IRIs, so it merges with `get_model_graph`) or `json`. Run-time phase only;
  it compiles and never executes, so it is not gated by `query_execute`.
  Tool counts: 25 single-model, 29 multi-model (30 distinct).

### Changed

- **`explain_rule` names the tables behind a rule**, from the rule's lineage
  (`reads tables: ...`, best-effort), and points to `get_lineage` for the graph.
  `explain_artefact` and the `write_business_rule` prompt mention `get_lineage` too.

### Fixed

- **An artefact miss no longer looks like an expired session.** Session-expiry
  detection matched any 404 whose detail held both "session" and "not found",
  so `Dimension 'Session Count' not found` replaced the healthy session and lost
  its loaded models. It now matches only the API's own wording
  (`Session '<id>' not found`, or `Session not found` from older APIs), after
  the structured `SESSION_NOT_FOUND` code and 410.

## [2.31.0] - 2026-09-24

Tracks OrionBelt Semantic Layer API **v2.31.x**. No tools added or changed.

### Added

- **Role dimensions (`pathName` on a dimension).** API 2.31 lets a dimension set
  `pathName` next to `via` to pin itself to one named join, so several roles of
  one data object (sales and support employee of an order) fit in one query.
  `describe_model` and `list_artefacts` show it as `via Orders path support`, and
  the OBML reference's role-playing section documents the field with an example.
- **Error reference: `INVALID_DIMENSION_PATH` and `AMBIGUOUS_VIA`.** The two new
  load-time checks for role dimensions are listed with their fixes.

## [2.30.1] - 2026-09-18

Tracks OrionBelt Semantic Layer API **v2.30.x** unchanged: the compatibility
gate compares `major.minor`, so this is a server-only fix release.

### Fixed

- **Protocol negotiation: accept the `2026-07-28` protocol version.** `fastmcp`
  moves from 3.x to 4.x (`mcp` 1.29 to 2.2), whose streamable-HTTP transport
  knows the SEP-2549 protocol. On 3.x, a client offering it got
  `400 Bad Request: Unsupported protocol version` and had to fall back a
  version before it could work: 12 such rejections came from the Claude
  connector against the public deployment in one week. The 4.x package layout
  moves `Prompt`, so `fastmcp.prompts.prompt` becomes `fastmcp.prompts`.
- **`prompts/list` no longer fails on static prompts.** The SDK's `Prompt` model
  rejects unknown attributes in `mcp` 2.x, so setting `result.text` on it raised
  and clients saw an empty prompt list. The text now rides in `_meta`.
  `_list_prompts` never calls `to_mcp_prompt`, which is why the existing prompt
  tests passed through the break; a protocol-level round trip covers it now.

## [2.30.0] — 2026-09-13

Tracks OrionBelt Semantic Layer API **v2.30.x**. The compatibility gate compares
`major.minor` against the API's `/health` version, so this release is required
to run against a 2.30 API.

API 2.30.0 is the first release in a while that widens the REST surface this
server wraps: OBML gained a `rules:` block (business rules compiled to the
query that reports their findings) and `externalConceptMappings` with
`ontology.prefixes` (links from artefacts into an external ontology), each with
its own endpoints, and the SPARQL endpoint now reports unbound variables. Seven
tools are added and three existing outputs learn the new fields. Counts: 24 in
single-model mode, 28 in multi-model, 29 distinct (they overlap in 23).

### Added

- **Business rules: `list_rules`, `explain_rule`, `evaluate_rule`,
  `evaluate_rules`.** `list_rules` wraps `GET .../rules` (every rule with its
  type, derived level, findings semantics, severity, grain, what it reads and
  depends on, plus statistics). `explain_rule` wraps `GET .../rules/{name}`
  and appends the SQL the rule compiles to for the session's dialect, the way
  `get_example` shows a compiled preview; a rule that does not compile says
  why instead. `evaluate_rule` wraps `POST .../rules/{name}/evaluate` and
  lists the findings (members for classification and eligibility rules,
  violations for validation and constraint rules); it is gated by the
  `query_execute` capability like `execute_query`. `evaluate_rules` wraps
  `POST .../rules/evaluate` into a report with per-rule status, counts, sample
  findings and errors; it is deliberately not gated, because `dry_run=True`
  compiles every rule without executing and so works with execution off.
  There is no `compile_rule` tool: `explain_rule` and a dry run cover it.
- **Ontology links: `find_concept_mappings`, `list_concept_namespaces`,
  `list_unmapped_artefacts`.** The discovery endpoints under
  `.../concept-mappings`: every mapping with the artefact it sits on, its SKOS
  relation (`broader` means the external concept is the broader one), the
  concept expanded to an absolute IRI and its provenance, filterable by
  concept, namespace, relation and artefact type; the namespaces a model links
  into, most used first, with declared prefixes nothing uses yet; and the
  artefacts still without a link.
- **`write_business_rule` prompt.** The four things an agent gets wrong
  without being told: level is derived from what the condition reads, an
  aggregate rule compares only dimensions of its grain, validation and
  constraint findings are violations (the condition negated), and references
  must match level and grain and form a DAG.

### Changed

- **`describe_model` shows ontology links and rules.** The schema response has
  carried `ontology_prefixes` and per-artefact `external_concept_mappings`
  since API 2.30.0 and the renderer dropped both, so an agent never learned an
  artefact is `exact schema:Product`. Every artefact now lists its mappings
  with provenance, the model's prefixes and model-level mappings get an
  `ONTOLOGY:` section, and a `RULES:` line (counts by type, best-effort from
  the rules endpoint) points at the rule tools.
- **`query_model_graph_by_sparql` surfaces warnings.** API 2.30.0 walks the
  query algebra and reports every variable used but never bound (a typo in
  `ORDER BY` or `SELECT`), which used to be silently ignored. The tool used to
  drop that list and return the rows as if nothing were wrong.
- **`debug_validation` prompt covers the new error codes.** The eleven rule
  codes (`RULE_PARSE_ERROR` ... `INVALID_RULE_SEVERITY`) and the eight
  ontology-link codes (`ONTOLOGY_PARSE_ERROR` ... `ONTOLOGY_PREFIX_CONFLICT`)
  with cause and fix.

## [2.29.0] — 2026-09-11

Tracks OrionBelt Semantic Layer API **v2.29.x**. The compatibility gate compares
`major.minor` against the API's `/health` version, so this release is required
to run against a 2.29 API.

No router, request or response schema, and no query-model field changed between
API v2.28.0 and v2.29.0, so no tool was added, removed or re-signatured, and the
counts are unchanged: 17 in single-model mode, 21 in multi-model, 22 distinct.
What did change reaches this server anyway, because it is a REST client: the
API can now serve HTTPS itself (`API_TLS_CERT` / `API_TLS_KEY`) and require a
client certificate (`API_TLS_CLIENT_CA`). Against an API configured that way,
this server could not connect at all.

### Added

- **Client-side TLS to the API: `API_CA_CERT`, `API_CLIENT_CERT`,
  `API_CLIENT_KEY`.** The counterpart to the API's `API_TLS_*`, and the same
  three settings the API's own CLI gained for `obsl --server` in 2.29.0
  (`OBSL_CA_CERT` / `OBSL_CLIENT_CERT` / `OBSL_CLIENT_KEY`), built the same way.

  Before this the connection could present no certificate and trust no private
  CA short of `SSL_CERT_FILE`, so an API requiring mutual TLS — or a gateway in
  front that asks for a certificate — refused the handshake and every tool with
  it. That is a wall rather than a degradation. All three unset, nothing
  changes: httpx's default trust store and no client certificate.

  The certificate material is loaded when the server starts, on **every**
  transport — including HTTP, which otherwise defers everything to the first
  request — so a path that is missing, unreadable, or present but not what it
  claims stops startup naming the setting and the file. Without that it would
  surface on the first tool call as an SSL error from inside httpx naming
  neither.

  - **`API_CA_CERT` replaces the trust store rather than extending it.**
    Without it the context is built from httpx's own default, not
    `ssl.create_default_context()`: the two are different stores (certifi vs
    OpenSSL's, which on some platforms is nearly empty), so adding a client
    certificate must not silently change which authorities the API is checked
    against. A test compares the two CA sets directly.
  - **Certificate settings on an `http://` `API_BASE_URL` are refused.** There
    is no handshake, so nothing would be presented or verified — a
    configuration that reads as TLS and is not, which is the failure the API's
    own loader refuses to start over.
  - **Encrypted private keys are refused rather than prompted for.** With no
    password callback OpenSSL prompts on the terminal, and under `stdio` stdin
    is the MCP pipe: the prompt would read protocol bytes or hang. The callback
    OpenSSL runs only for an encrypted key is what lets the error say so.
  - There is still no way to disable verification.

  A context rather than httpx's `cert=` / `verify=<str>`, both deprecated in
  0.28; a test pins their absence as an error. And one test performs a real
  mutual-TLS handshake against a local listener: respx intercepts the
  transport, so no mocked test ever reaches the wire.

- **An `API TLS:` line in the startup banner** reporting what the API hop ended
  up with — plaintext, verified against the default store or `API_CA_CERT`,
  with or without a client certificate — so confirming it needs no packet
  capture.

### Changed

- **Connection failures to the API say why, and name the setting to fix.**
  Against an API that serves TLS itself, the two likeliest failures are
  configuration on this side, and neither read as TLS. An untrusted API
  certificate logged *"Cannot reach … — is the service running?"* about a
  service that was running. A refused client certificate was worse: under TLS
  1.3 the rejection arrives after the handshake has "succeeded", as the server
  dropping the connection, and that `RemoteProtocolError` was caught by nothing
  — startup died on a raw traceback. Found by running this server against a
  real 2.29 API with `API_TLS_CLIENT_CA` set, not by the mocked suite.

  Every transport error is now caught, on startup and on tool calls alike, and
  mapped: an untrusted certificate points at `API_CA_CERT`, a missing or
  rejected client certificate at `API_CLIENT_CERT` / the API's
  `API_TLS_CLIENT_CA`, and a dropped `https://` connection with no client
  certificate configured says one may be required. A plain refused connection
  keeps its old message.

- **The README no longer says an HTTP service gets TLS only from an ingress.**
  True of the API's REST surface until 2.29.0, false since. The note now frames
  the API's `*_TLS_*` settings as the server half, none of them read here, and
  points at the new client half.

- **The Cloud Run note names the ways access can be settled rather than
  prescribing IAM.** 2.28.0 told operators to confirm the service requires an
  IAM invoker, which is only one of three answers — an `--ingress` restriction
  or an authenticating load balancer settles it just as well. OBSL's own rollout
  uses exactly that: `--allow-unauthenticated` together with
  `--ingress internal-and-cloud-load-balancing` and Cloud Armor on the LB, a
  closed service rather than an open one. The note as shipped would have fired
  on that deployment prescribing a fix for something already solved a different
  way, which is how a correct warning gets learned as noise — the failure the
  scoping in 2.28.0 was designed to avoid, arriving from the other side. The
  README passage and `MCP_BEHIND_PROXY` guidance match.

## [2.28.0] — 2026-09-10

Tracks OrionBelt Semantic Layer API **v2.28.x**. The compatibility gate compares
`major.minor` against the API's `/health` version, so this release is required
to run against a 2.28 API.

Nothing in 2.28.0 reaches the REST surface this server wraps. No router, request
or response schema, and no query-model field changed between v2.27.0 and
v2.28.0; the sole API-side edit is `app.py` wiring Flight TLS into startup.
Everything the release added sits on the two SQL wire surfaces — TLS on the
pgwire and Arrow Flight listeners, multi-statement simple queries, and DuckDB
attaching a model as a Postgres catalog via `ATTACH … (TYPE postgres)`. Those
are client paths parallel to this server rather than under it. No tool was
added, removed or re-signatured, and the counts are unchanged: 17 in
single-model mode, 21 in multi-model, 22 distinct.

### Added

- **A startup warning when the HTTP transport is exposed with nothing in front
  of it.** The counterpart to the API's own 2.28.0 warning for Flight SQL
  authenticating over plaintext gRPC, and the same reasoning: a deployment that
  reads as protected and is not is worse than one that is visibly neither.

  The HTTP/SSE transport terminates no TLS and authenticates no caller — it
  expects an ingress to do both. Exposed directly, anything that reaches the
  port can call every registered tool,
  including `execute_query` where the capability is enabled, spending this
  server's own `API_KEY` against the API over a channel readable in transit.
  The credential itself never crosses that hop; the access it buys does.

  The warning is scoped to evidence of exposure rather than firing on every HTTP
  start — a non-loopback bind, off Cloud Run (`K_SERVICE`), without the new
  acknowledgement below. A warning that fires on the correct deployment is one
  operators learn to scroll past, which costs more than it saves. A bind host
  that would need resolving to classify counts as exposed: a warning that did
  not need saying costs a line, one that did and was not said costs the port.

  Cloud Run gets an informational note rather than silence, because it does only
  half the job. TLS is automatic there — the service URL is HTTPS and plain HTTP
  is forwarded to the container, so the mandatory `0.0.0.0` bind says nothing
  about exposure — but caller authentication is a deploy-time IAM choice this
  process cannot read, and `--allow-unauthenticated` leaves the service reachable
  by anyone who learns the URL. Suppressing the alarm and saying nothing else
  would let silence read as proof of protection, which is the failure the warning
  exists to prevent. The note names the half that is still the operator's.

  `stdio` is untouched and warns about nothing — it is pipes to a child process,
  with no socket to expose.

- **`MCP_BEHIND_PROXY`** (default `false`), acknowledging an ingress the server
  has no way to detect that terminates TLS *and* authenticates callers — both,
  not either. It silences the
  warning and does nothing else: it grants no capability and changes no
  behavior, so setting it wrongly misleads the reader of the log rather than the
  server.

- **A transport-security section in the README**, stating what each hop actually
  gets. Client → server is whatever the ingress provides, and nothing without
  one; server → API is TLS whenever `API_BASE_URL` is `https://` (the default),
  with certificates verified against httpx's default CA bundle (certifi) — there is no
  `verify=False` in the file and no setting to disable it short of an `http://`
  URL. It also records why the API's new `PGWIRE_TLS_*` and `FLIGHT_TLS_*`
  settings have no counterpart here: those are raw protocol listeners no
  ordinary reverse proxy can front, while an HTTP service gets TLS from any
  ingress.

## [2.27.0] — 2026-09-09

Tracks OrionBelt Semantic Layer API **v2.27.x**. The compatibility gate compares
`major.minor`, so this release is required to run against a 2.27 API even though
most of what 2.27 changed sits below the REST surface: the Flight executor taking
the driver's Arrow schema, `ob-dremio` moving to ADBC Flight SQL, and the result
cache storing one representation for every surface are all invisible here.

Two things in 2.27 do reach the wrapper, and both are in this release.

### Added

- **`validate_model` — validate a model without loading it, offline or against
  the live warehouse.** The API grew `online` / `dialect` query parameters on
  `POST /v1/validate` and `POST /v1/sessions/{id}/validate`, and this server had
  no validate tool at all: the only way to find out whether a draft was sound
  was to `load_model` it and read the errors off a load that either stored a
  model or failed. The new tool stores nothing and returns no `model_id`.

  With `online=true` the API probes the configured datasource for every table
  and column the model declares. That closes the one gap offline validation
  cannot reach: the validator resolves a model against *itself*, so a data
  object's `database` / `schema` / `code` and a column's `code` are opaque
  strings all the way to codegen — a model can be structurally perfect and still
  name a table that was dropped or a column that was renamed, and the first
  thing to say so is the warehouse, at query time, to whoever ran the query
  rather than to whoever wrote the model. The probe is one `SELECT … LIMIT 0`
  per data object: a plan, no scan.

  `dialect` here names a **connection to open**, not SQL to generate. Unlike the
  `dialect` on the query tools it does not fall back to the model's
  `settings.defaultDialect` — it defaults to the server's `DB_VENDOR`, because a
  model declaring `defaultDialect: snowflake` on a DuckDB deployment would
  otherwise be probed by opening a Snowflake connection that does not exist and
  report every data object unavailable. It is sent only alongside `online`, so
  an offline call cannot imply a connection nothing will open.

  Registered in **bucket 1** (listed in both phases), on the same footing as
  `run_batch`: it takes its model inline and depends on no prior session state.
  Multi-model mode routes to the session-scoped `/validate`, which forwards
  `extends` and `inherits` to the validator; single-model mode routes to the
  stateless shortcut, which reads **neither** off the request body, so the
  single-model signature offers neither and the shared implementation refuses
  both. Sending them would have come back `valid: true` for the base model
  while the caller believed the fragments were checked — a silent partial
  validation, which is worse than no validation. (The asymmetry is the API's:
  `shortcut_validate` calls `store.validate` without `extends_yaml` /
  `inherits_model_id`. Worth fixing upstream; until it is, this wrapper does
  not promise a merge the route cannot do.)

### Changed

- **Validation findings render their `suggestions` and `context`.** The
  endpoints answer with `ErrorDetail`, which carries both, and the shared
  formatter rendered neither — so `UNKNOWN_COLUMN` dropped the candidate names
  the API had already matched against, and the `DATASOURCE_*` family dropped
  the table and column it named. Both are emitted only when present, so a
  `StructuredWarning` payload (which has no `suggestions` at all) renders
  exactly as before.

- **The startup banner counts the registry instead of a constant.** It logged a
  hardcoded 16 / 20 that no longer matched the registrations — the kind of
  number only a human keeps in step, which is to say the kind that goes stale.
  It is now read off the registered tools, and returns `None` (logged as `?`)
  rather than failing a startup over a banner line. A test asserts the derived
  count against the live surface, and a second asserts the absolute 17 / 21 /
  22 / 16 the README claims, each mode in a freshly imported module because the
  registry accumulates across registrations within one process.

- **The `debug_validation` prompt carries the codes 2.27 can now return.** Eleven
  additions, in three groups:

  - the `DATASOURCE_*` family (`TABLE_MISSING`, `COLUMN_MISSING`, `COLUMN_CASE`,
    `TYPE_MISMATCH`, `UNAVAILABLE`, `UNSUPPORTED_DIALECT`, `PROBE_FAILED`),
    which only `validate_model(online=true)` raises;
  - `RESULT_TYPE_LOSES_GRAIN`, new in 2.27, and `TIME_GRAIN_ON_NON_TEMPORAL`,
    which predates it and was never documented here. The first is the one worth
    reading: a temporal `resultType` is emitted as a CAST that sits in the GROUP
    BY as well as the projection, so declaring one narrower than the dimension's
    `timeGrain` does not relabel the column — it merges buckets and changes the
    measures, silently, because nothing about it is a SQL error;
  - `INVALID_MEASURE_EXPRESSION`, which extends to a measure formula the parse
    check a computed column already got, and the `DECLARED_TYPE_NOT_APPLIED`
    warning, raised when a result column cannot be reconciled to the type the
    model declares for it and is returned as the engine's own type instead.

- Tool counts: **17** in single-model mode, **21** in multi-model, 22 distinct
  across both (overlapping in 16).

## [2.26.1] — 2026-08-31

A patch release that ships no server change: `server.py` is byte-identical to
2.26.0 and no tool was added, removed or re-signatured. It exists because the
Docker image is the only artifact that embeds `uv.lock`, and the image is only
built on a version tag — so the dependency fixes below, and the license report
added earlier, reach nobody until a tag exists. The PyPI wheel ships `server.py`
alone and declares its dependencies as ranges, so it is unaffected either way.

Tracks OrionBelt Semantic Layer API **v2.26.x** unchanged; the compatibility
gate compares `major.minor`, so this runs against the same API releases 2.26.0
does.

### Added

- **Third-party license reporting for the Docker image.** The PyPI package ships
  only `server.py` and bundles nothing, but the image carries the whole runtime
  virtualenv — 71 packages plus the Debian base — and that is redistribution.
  Each wheel already installs its own license file into site-packages; the image
  now also carries `/app/LICENSES-THIRD-PARTY.txt`, a single aggregate of every
  license text, plus `/app/LICENSE` for the server's own Apache-2.0 terms. The
  aggregate is generated during the build from the synced venv rather than
  committed, so it cannot drift from `uv.lock`.
- `scripts/gen_third_party_licenses.py` (stdlib-only, runs in the builder stage)
  and the `scripts/gen-third-party-licenses.sh` wrapper, which materializes a
  throwaway runtime-only environment so development dependencies stay out of the
  report. The wrapper resolves for the *image's* target (Linux / CPython 3.14)
  rather than the host, so an audit run from macOS reports the same 71 packages
  the image ships instead of silently dropping `jeepney` and `SecretStorage`.
  Packages that declare no machine-readable license fall back to identification
  from their license text — `caio` was the only one — and any that ship no text
  at all are listed explicitly at the end (`fastmcp-slim` and `py-key-value-aio`,
  both Apache-2.0 by metadata).

  Every **Python** runtime dependency is permissively licensed: MIT, BSD,
  Apache-2.0, ISC, Unlicense, PSF-2.0, and MPL-2.0 for `certifi`. None is
  copyleft, and no dependency ships a `NOTICE` file, so Apache-2.0 §4(d) does
  not apply. The Debian base inherited from `python:3.14-slim` is separate and
  does include GPL/LGPL system packages (`coreutils`, `libc6`, `bash`, …), as
  every Debian-based image does; their licenses ship in the image under
  `/usr/share/doc/<package>/copyright` and `/usr/share/common-licenses/`, and
  the aggregate file says so rather than implying it covers them.

### Security

- **Every runtime dependency carrying a published advisory is bumped**, closing
  all 21 open Dependabot alerts (9 high, 6 moderate, 6 low). Every one is
  transitive — none is declared in `pyproject.toml`, so no constraint moved and
  the wheel's dependency set is unchanged:

  | package | from | to |
  | --- | --- | --- |
  | `mcp` | 1.26.0 | 1.29.1 |
  | `cryptography` | 46.0.5 | 50.0.1 |
  | `pyjwt` | 2.11.0 | 2.13.0 |
  | `python-multipart` | 0.0.29 | 0.0.32 |
  | `idna` | 3.11 | 3.19 |
  | `pygments` | 2.19.2 | 2.21.0 |

  `mcp` and `cryptography` arrive through `fastmcp` (the latter via `authlib`
  and `pyjwt[crypto]`), `idna` through `anyio` and `email-validator`, `pygments`
  through `rich` and `pytest`. Because these live only in `uv.lock`, the Docker
  image is the sole artifact that changes; `LICENSES-THIRD-PARTY.txt` is
  generated from the lock during the build and picks the new versions up on its
  own.
- **Every GitHub Action is pinned to a commit SHA.** A tag like `v7` is a
  movable label, so `uses: actions/checkout@v7` ran whichever commit the action's
  owner had it pointing at when the job started. All 22 references across the
  four workflows now name a 40-character SHA with a `# vX.Y.Z` comment giving the
  exact patch release it was cut from.
- **Workflows are read-only by default.** `docker-publish.yml` and
  `pypi-publish.yml` gained `permissions: contents: read`; the only write scope
  anywhere is `id-token: write`, on the single PyPI publish job that needs it for
  OIDC. Docker Hub authenticates with `DOCKERHUB_TOKEN`, not the `GITHUB_TOKEN`,
  so no job in the image pipeline needs write access to the repository.
- `scripts/check-action-pins.sh`, which verifies that those pins actually match
  the releases their comments claim. Pinning alone makes every reference an
  unreadable hash, and nothing otherwise stops a pull request from swapping the
  SHA for a commit taken from a fork while leaving `# v7.0.1` in place — forks
  share object storage with their parent, so such a commit is reachable under the
  real repository's URL and the diff looks like a routine bump. The script
  requires a real SHA, an owner on its `ALLOWED_OWNERS` allowlist (`actions`,
  `astral-sh`, `docker`, `peter-evans`, `pypa`), and a comment naming an exact
  patch release, then resolves that tag upstream with `git ls-remote` — no token,
  no rate limit — and fails when the commit it names is not the one pinned. It
  fails closed: a lookup that could not be made at all is a failure, not a pass.
  `--offline` skips the network and checks SHA and comment format only.
- The check runs as the `pins` job in CI, and as the first step after checkout in
  both tag-triggered publish workflows, so a release cannot ship artifacts built
  by steps whose pins were never verified. It is placed before any other action
  deliberately: an action that has already run could have rewritten the
  workspace, this script included.

## [2.26.0] — 2026-08-25

Tracks OrionBelt Semantic Layer API **v2.26.0**. The API's REST surface is
unchanged in this release — no endpoint, request shape or response shape moved,
so no tool was added, removed or re-signatured. What changed is what the API
*accepts* and what it *reports*, and this release carries that into the error
reference and picks up the version gate.

**The function catalog grows without a code change.** `cast(x, 'type')` and
`to_number(x)` join the portable catalog upstream. `get_function_catalog()`
fetches `GET /v1/reference/functions` and renders whatever it returns, and the
response model is unchanged, so both entries — with their semantics and
examples — appear on their own. `to_number` is the one worth knowing about: text
that does not name a number is NULL on all eight dialects, where a bare cast is
NULL on ClickHouse, **0** on MySQL and an error on the other six. The simple
`CASE x WHEN a THEN r END` form now parses too, alongside the searched form.

**Added `INVALID_COLUMN_EXPRESSION` to the `debug_validation` reference.** New
upstream, and the one a host is most likely to meet: a computed column whose
`expression` does not parse is now refused at model **load** rather than
compiled into SQL naming a column no table has. A `load_model` call that
succeeded against API 2.25.x can fail against 2.26.0 for this reason, and the
entry says why and what the parser accepts. It also covers the unclosed-call
check — `ROUND({Amount}, 2 * 100` used to have its paren invented for it, which
silently moved what the call wrapped and returned a different number from
`ROUND({Amount}, 2) * 100`.

**Added `INVALID_METRIC`.** Pre-existing upstream but never documented here, and
2.26.0 makes it reachable a new way: a period-over-period metric combined with
measures from independent facts is now refused rather than compiled into SQL
that names a table its own `FROM` does not have.

**Added a `Warnings (non-blocking)` section** to the same reference, covering
the two new warning codes — `NARROWING_DATA_TYPE` (a measure's `dataType` too
narrow for its source column: raises on most engines, saturates on MySQL, wraps
on ClickHouse) and `OUT_OF_SCOPE_TABLE` (compiled SQL naming a table its own
`FROM` does not provide) — plus `NON_PORTABLE_FUNCTION`, which the catalog tool
already referenced but which had no entry of its own.

**Two upstream result changes to be aware of**, neither of which the MCP can see
or announce: a time-grained dimension now carries the type its model declares,
so a `resultType: date` dimension arrives as `DATE` rather than a timestamp on
DuckDB or a `timestamptz` on PostgreSQL; and a **filtered** period-over-period
query returns different numbers, because the filter now reaches the measures —
they were previously computed over rows the filter excluded.

Version bump only otherwise: the `major.minor` compatibility gate means an MCP
built for 2.25.x refuses to start against an API on 2.26.0.

## [2.25.0] — 2026-08-20

Tracks OrionBelt Semantic Layer API **v2.25.0**. One new design-time tool, one
corrected dialect payload, and a class of rendering bugs where the MCP read a
response by field name that the API sends by alias.

**Fixed: `describe_model` rendered fields from the wrong payload.** In
multi-model mode it called `GET /v1/sessions/{sid}/models/{mid}`, which returns
the `ModelDescription` *summary* dataclass — its `MeasureInfo` carries only
name, type, aggregation, expression and synonyms, with no `dataType`, no
`defaultValue`, no `columns` and no `total`, and the description itself has no
`filters`, `extends` or `inherits`. It now calls that model's `/schema`, which
returns the same `SchemaResponse` the single-model shortcut already used, so
both modes describe a model from one shape and the renderers need no per-mode
branch.

**Fixed: the SETTINGS block never rendered, in either mode.** It was read from
the describe payload, but no schema response carries a `settings` field —
neither `ModelDescription` nor `SchemaResponse`. `/v1/settings` is the only
route that reports it, so `_fetch_effective_settings` now fetches it there and
`describe_model` merges it. The fetch is scoped with `session_id` + `model_id`,
which is what pins the block to one model: a session holding several omits it
rather than guessing. `load_model` scopes its fetch the same way, since the
dialect and timezone resolution chains also start at the model's own settings.

**Fixed: `dataType` and `timeDimension` never rendered.** Same root cause, and
it predates this cycle: FastAPI serialises a response model **by alias**, so
`MeasureDetail.data_type` arrives as `dataType` while its unaliased sibling
`result_type` stays snake_case. The mixed casing is per-field rather than
per-payload, so it cannot be normalised wholesale — the new `_aliased()` helper
reads the alias with a snake_case fallback, the idiom already used ad-hoc for
`windowFunction`, `orderDirection` and `filterContext`. `defaultValue` was
already dual-spelled and now routes through the same helper.

**Fixed: stdio startup logged 15/19 registered tools.** `get_function_catalog`
registers mode-independently, so the real counts are 16 single-model and 20
multi-model, matching the README.

**Dependencies.** Pinned resolutions moved fastmcp 3.4.6 → 3.4.7 (a CIMD
`private_key_jwt` audience fix), pydantic-settings 2.14.2 → 2.15.0, and the ruff
dev pin 0.16.1 → 0.16.3. All declared ranges are unchanged.

**Added: `get_function_catalog`.** Wraps `GET /v1/reference/functions`, the
API's portable scalar-function catalog. An LLM composing an OBML expression
previously had to guess which function names survive compilation, and found out
at the warehouse. The tool answers that up front: 39 entries grouped by `group`
(numeric, conditional, string, datetime, json — emitted in the API's own order,
so a group added later needs no MCP change), one line each carrying the
signature, result type, arity and summary, then the `semantics` sentence and the
worked examples.
The semantics line is the point — it pins the rule that actually differs
between engines (`concat` propagates NULL, `length` counts characters,
`round` breaks ties away from zero, `greatest`/`least` propagate NULL), so the
model does not assume its own warehouse's behaviour. The response closes with
the catalog's `escape_hatch` sentence: a call outside the catalog is still
emitted verbatim, it just pins the model to the engines that have it. Wrong
arity is a model validation error (`WRONG_FUNCTION_ARITY`), caught at load time.

The catalog is static for a given API version, so it is fetched once and cached
for the process, like the OBML reference. It is a **design-only** tool
(bucket 2) — authoring reference, hidden once a model is loaded. Tool counts
become 16 single-model / 20 multi-model / 21 distinct.

**Fixed: `list_dialects` read two fields the API does not send.** The same API
change that added the function catalog inverted `GET /v1/dialects`. A dialect
still declares internally what it *cannot* do — so an aggregation or catalog
entry added later needs no edit in the seven dialects that handle it — but the
response now publishes the complement: `supported_aggregations` and
`supported_functions`, each sorted, replacing `unsupported_aggregations`. That
is the question a client is actually asking, and answering it positively saves
every caller a second call to fetch the full vocabulary and subtract.

The MCP enumerates dialect fields explicitly rather than dumping the payload, so
it did not error on the rename — it silently printed capability flags and
nothing else. Both vocabularies are now rendered, one per indented line rather
than appended inline, because the positive form lists most of each vocabulary
and is far too long to read at the end of the capability line. A name absent
from a dialect's line is a name that dialect cannot compute. This is the
catalog's companion: `get_function_catalog` says what an entry means,
`list_dialects` says where it runs. The `debug_validation` prompt's two
references to the old field names were corrected with it.

**A measure's `defaultValue` is described.** `MeasureDetail` gained the field:
the value reported when the aggregate has nothing to add up, which a filtered
measure reaches routinely and which engines disagree about (ClickHouse returns
0 over an empty row set where Postgres and DuckDB return NULL). It changes the
answer, and both measure renderers — `describe_model` and the one behind
`find_artefacts` — dropped it, so a model could report 0 where the description
implied NULL. `0` and `false` are meaningful values here, so the check is
against `None` rather than falsiness, and the value is JSON-rendered to keep
`0` and `"0"` apart.

**A join graph says which edges are required.** `JoinEdge` gained `required`:
false compiles to `LEFT JOIN`, true to `INNER JOIN`. `get_join_graph` already
annotated `[secondary]` and `path=`, but not the flag that decides whether an
unmatched row survives — now rendered as `[required: INNER]`. The default
LEFT join stays unannotated.

**A model's query timezone, week start and expression mode are described.**
`ModelSettingsInfo` gained `queryTimezone`, `weekStart` and `expressionMode`,
and `describe_model` enumerates settings explicitly, so all three were dropped.
The last two carry server-side defaults (`monday`, `permissive`) and the API
reports them whether or not the model wrote them — a client asking which
calendar or expression mode applies wants the answer, and an absent key cannot
distinguish "unset" from "unsupported by this server". Both change results:
`weekStart` moves every weekly bucket, and `expressionMode` decides whether a
function outside the portable catalog is a `NON_PORTABLE_FUNCTION` warning or a
hard error — which is exactly the escape hatch `get_function_catalog` describes,
so a model set to `portable` is something the agent has to know before composing
an expression.

**Four new error codes in the `debug_validation` prompt.**
`WRONG_FUNCTION_ARITY` (model validation — a catalog function called with the
wrong argument count; only catalog names are checked), plus
`UNSUPPORTED_FUNCTION`, `AMBIGUOUS_TABLE_REFERENCE` and
`UNSUPPORTED_NESTED_ACCESS` (dialect-capability 422s at query time, raised by
the compile and execute paths and returned per-query by `run_batch`). The last
covers a nested data object — one declared with `nestedIn`, whose rows are a
parent's array column — read on a dialect with no FROM-clause unnest; the `code`
table fallback is not equivalent, and says so with a `NESTED_SOURCE_FALLBACK`
warning.

The endpoint only exists on API builds carrying the function catalog. A 404 is
translated into a message saying the connected API predates it, rather than
surfacing a raw HTTP error — so a MCP service rolled ahead of the API fails
legibly instead of cryptically.

## [2.24.0] — 2026-08-04

Tracks OrionBelt Semantic Layer API **v2.24.0**. One tool loses a parameter;
no tool is added or removed, so the tool counts are unchanged (15 single-model
/ 19 multi-model / 20 distinct).

**Deprecated: `include_ontology` on `export_model_to_osi`.** The API removed the
OSI ontology emit — generating an ontology *out of* a logical semantic model is
backwards, and the Ossie ontology is a separate spec layer rather than core.
`GET /v1/sessions/{id}/models/{mid}/osi` now answers **410 Gone** to
`include_ontology=true` and no longer returns `ontology_yaml` /
`ontology_validation` at all. The MCP mirrors the API's stance rather than
diverging from it: the parameter is **kept** on the tool, omitted from the
upstream request when false, and refused locally with a message naming the
replacement when true — so the failure is a clear MCP-level error instead of a
round-trip to a 410. It is *not* deleted, because the generated tool schema
sets `additionalProperties: false`; removing the parameter would turn a caller
still sending the old default `include_ontology: false` into a pydantic
validation error before the handler ever ran. Those callers keep working
unchanged. Core-spec OSI export — the tool's default behaviour — is unchanged,
as is `load_model(osi_yaml=...)` in the other direction. Note the OBSL RDF
ontology graph (`get_model_graph`, `query_model_graph_by_sparql`) is a
separate, core feature and is untouched.

**Prompt reference updated for the cross-fact grain work.** The API gained
`anchor:` on measures (the data object whose grain a multi-fact expression is
evaluated at) and query-level `allowFanOut` (records that join-induced row
duplication is intended, suppressing the fan-out warning; the SQL is identical
either way). Both are document fields the MCP passes through opaquely, and both
already reach callers through the live `get_json_schema` / `get_obml_reference`
fetches — so no tool signature changes. The static `write_query` prompt now
documents `allowFanOut`, and the `debug_validation` prompt gains the new
`ANCHOR_REQUIRED_AMBIGUOUS_KEY` error and `CONFORMED_GRAIN_ASSUMED` warning.

**Stateless HTTP transport.** The `http` transport now runs with FastMCP's
`stateless_http=True` by default, dropping the per-connection MCP session: no
`Mcp-Session-Id`, no stream resumability, no server-initiated messages — each
request is self-contained. Nothing here depended on that state (the design-time
↔ run-time tool phase is derived from explicit loaded-model state, never from
the connection, and no tool issues progress/sampling/elicitation requests), so
instances can sit behind a load balancer without session affinity. The new
`MCP_STATELESS_HTTP` env var (default `true`) restores the old per-connection
sessions when set to `false`; it is ignored for `stdio` and forced off for
`sse`, which requires a long-lived per-connection stream. Note this covers the
*transport* session only — the upstream API session and the loaded-model set
remain process-global and shared per instance, unchanged.

**Dependencies.** fastmcp pinned resolution moved 3.4.4 → 3.4.5 (the declared
range `>=3.4,<4` is unchanged).

## [2.23.0] — 2026-07-21

Tracks OrionBelt Semantic Layer API **v2.23.0**. No MCP tool is added, removed,
or changed, and the MCP wraps no new endpoint — but this release is **not**
behaviorally invisible the way a pure packaging bump is, because the MCP relays
REST query results verbatim and the API changed the shape of DECIMAL cells.

The API's v2.23.0 headline is **exact high-precision DECIMAL preservation**
(API issue #136). Values wider than IEEE-754 double precision (past ~15–16
significant digits) previously lost precision because the executor cast every
`Decimal` to `float`. The `Decimal` is now carried end to end, and **raw REST
JSON delivers DECIMAL cells as exact decimal strings** (e.g.
`"123456789012345678.90"`) instead of rounded floats. Because `execute_query`
and `run_batch` pass the API's JSON response through unchanged, **MCP consumers
now see governed DECIMAL columns as decimal strings**, and the `columns[].type`
hint for such columns is `"decimal(p, s)"` (alongside the existing `string`,
`number`, `datetime`, `binary`). This needed no MCP code change — the
passthrough already preserved strings — but it is a consumer-visible output
shape, so it is called out here. `format_values` output, TSV output, and the
number/datetime/binary types are unchanged.

Also fixed in the API, and invisible here, is an Arrow Flight catalog-probe
regression under sqlglot 30 (#237) and the driver test suites now running in CI
(#238, #239) — all internal to the API's Flight SQL surface, which the MCP does
not touch.

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.22.0] — 2026-07-15

Tracks OrionBelt Semantic Layer API **v2.22.0**. This is a version-tracking
release: no MCP tool is added, removed, or changed, and no request/response
shape the MCP wraps is altered. The API's REST surface (routers, schemas, the
query model, the OBML schema) is byte-identical to v2.21.0.

The API's v2.22.0 work is **Python 3.14 support** (all three Docker images move
to `python:3.14-slim`, and 3.14 joins the CI test matrix), an upgrade to
**sqlglot 30** — which renamed the `Select` args colliding with Python keywords
(`from` → `from_`, `with` → `with_`) and forced matching changes in the OBSQL
translator and pgwire router — and **widened `pyarrow`/`structlog` constraints**
so the cp314 wheels the 3.14 images need can resolve. All of it is internal to
the API: the MCP speaks HTTP and is unaffected by the API's SQL-parsing or
packaging internals.

Also fixed in the API, and likewise invisible here, are four `osi-orionbelt`
0.1.1 converter bugs (metrics whose SQL referenced physical codes were dropped
on the OSI round trip, colliding dimension names were silently overwritten,
display names containing spaces emitted invalid OBML, and `validate_osi` raised
`AttributeError` on malformed input). The MCP wraps no OSI conversion endpoint.

This repo had already independently picked up Python 3.14 in its own test
matrix and Docker base image, so no packaging change was needed here.

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.21.0] — 2026-07-13

Tracks OrionBelt Semantic Layer API **v2.21.0**. This is a version-tracking
release: no MCP tool is added, removed, or changed, and no request/response
shape the MCP wraps is altered.

The API's v2.21.0 work is a **cross-session content-addressed model cache**:
identical OBML loaded into different sessions now compiles once and is shared
under a stable, content-derived `model_id` (widened to 16 hex characters)
instead of a random per-session id, and identical model + SQL now shares
result-cache entries across sessions. The MCP treats `model_id` as an opaque
token, so the wider, stable id flows through unchanged.

Most relevant here: the release **fixes the single-model shortcut resolution to
scope to protected sessions**. In admin-curated single-model mode the top-level
shortcut endpoints now ignore transient user sessions, so a duplicated
per-session copy of the curated model no longer triggers a spurious "multiple
models loaded across sessions" error — the exact 409 the MCP's own startup
model check hit against the demo deployment on the v2.20.0 audit. No MCP code
changes for this; it is resolved entirely on the API side of the shortcut
routes the MCP already calls.

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.20.0] — 2026-07-06

Tracks OrionBelt Semantic Layer API **v2.20.0**. This is a version-tracking
release: no MCP tool is added, removed, or changed, and no request/response
shape the MCP wraps is altered.

The API's v2.20.0 work is concentrated on surfaces the MCP does not wrap. The
`format=arrow` response became a length-prefixed result frame
(`application/vnd.orionbelt.result+arrow`: `[u32 json length][JSON envelope]
[gzip'd Arrow data]`), with the row data cached and the metadata envelope
rebuilt fresh per request — but the MCP uses the JSON transport, which is
unchanged, so nothing changes here. The Ontology Graph is now rendered from the
exported OBSL ontology (UI), gaining an **Export Onto** Turtle download, rotate
controls, and two new ontology predicates (`obsl:anchoredTo`,
`obsl:referencesColumn`) that live in the RDF/SHACL surface the MCP does not
serve.

The v2.20.0 fixes likewise sit below the MCP's wrapped shapes: cache hits now
report the cache-read time in `execution_time_ms` (was the original DB
execution time), empty/all-null results keep their column types on a cache hit
(the column schema is now cached), and `format=arrow` Accept negotiation and the
ontology graph's orphan expression/count nodes were corrected. The JSON schema
the MCP serves via `get_json_schema("obml")` and the `SchemaResponse` /
`QueryExecuteResponse` shapes are untouched.

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.19.0] — 2026-07-05

Tracks OrionBelt Semantic Layer API **v2.19.0**. This is a version-tracking
release: no MCP tool is added, removed, or changed, and no request/response
shape the MCP wraps is altered.

The API's v2.19.0 work adds **auto-synthesized row-count measures** — every
countable `dataObject` now yields a grain-anchored row-count measure (default
`"Sales Count"`), a governed named measure referenced in `select.measures`
rather than an ad-hoc `COUNT(*)`. New authoring knobs (`countable` /
`countLabel` per object, `exposeCounts` / `countLabelPattern` at model level)
live in the OBML JSON Schema, which the MCP serves live via
`get_json_schema("obml")`, so the new knobs surface automatically. The derived
count measures are computed on read and flow through the schema, explain,
search, and measure endpoints the MCP already wraps (the API switched those
routes from `model.measures` to `effective_measures`) — the `MeasureDetail` /
`SchemaResponse` shapes are unchanged, so the counts appear with no MCP code
change. The remaining v2.19.0 changes are on surfaces the MCP does not wrap:
two **pgwire SQL-injection fixes** in the Postgres wire's extended-protocol
parameter substitution, and a `format_values` docstring clarification (the flag
now also applies to the Arrow transport, which the MCP does not use).

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.18.0] — 2026-07-03

Tracks OrionBelt Semantic Layer API **v2.18.0**. This is a version-tracking
release: no MCP tool is added, removed, or changed, and no request/response
shape the MCP wraps is altered.

The API's v2.18.0 work adds an **Arrow IPC result format** to the execute
endpoints — `format=arrow` (or an Arrow `Accept` header) returns a typed,
locale-neutral `application/vnd.apache.arrow.stream`, gzip'd per the client's
`Accept-Encoding`, and the result cache now stores Arrow IPC internally. Arrow
is a binary stream aimed at the interactive UI and data clients; it is not
exposed through the MCP surface, which returns text to an LLM and continues to
advertise `output_format` of `json` (default) or `tsv`. The remaining v2.18.0
changes (interactive filter/sort in the UI, measure/metric HAVING click-filters,
the YAML editor "Jump to" navigator, cache codec internals) are on surfaces the
MCP does not wrap.

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.17.0] — 2026-06-28

Tracks OrionBelt Semantic Layer API **v2.17.0**. This is a version-tracking
release: no MCP tool is added, removed, or changed, and no request/response
shape the MCP wraps is altered. The API's v2.17.0 work does not touch the REST
surface the MCP delegates to — it is a local-first `obsl` command-line interface
plus Docker Hub publishing/image-rename CI, none of which the MCP wraps.

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.16.0] — 2026-06-23

Tracks OrionBelt Semantic Layer API **v2.16.0**. This is a version-tracking
release: no MCP tool is added, removed, or changed, and no request/response
shape the MCP wraps is altered. The API's v2.16.0 work is internal or on
surfaces the MCP passes through verbatim:

- **OBML and the QueryObject are now camelCase-only contracts.** The duplicate
  snake_case spellings were dropped from both JSON Schemas (OBML
  `max_staleness` / `intent_tags`; the query `order_by` is now `orderBy`), and
  **model-load and query endpoints now validate payloads against the published
  JSON Schema, returning `422` on a violation** (snake_case keys, a string
  `version`, or uppercase enum values are rejected). The MCP never authors OBML
  or rewrites query keys — it forwards the host's payload as-is — so this is
  enforced host-side; a `422` surfaces through the normal API-error path. The
  authoritative schema served by `get_json_schema` is fetched live from the
  API, so it already reflects the camelCase-only contract.

### Changed

- **`execute_query` docs use canonical camelCase.** The worked `query_json`
  example and the query-writing reference switched the lone snake_case query
  key `order_by` to `orderBy`, matching the now camelCase-only query schema.
  (Response-reading code that consumes the API's snake_case response envelopes
  — `data_objects`, `path_name`, `result_type`, etc. — is unchanged; only the
  host-facing query payload examples moved.)
- **Internal refactors and CI quality gates** (OBML contract manifest + drift
  gate, explicit compiler wrapper passes, service-layer extraction, module
  splits, architecture/coverage guards) with no SQL or endpoint behavior change.

The bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.15.0] — 2026-06-18

Tracks OrionBelt Semantic Layer API **v2.15.0**. This is a version-tracking
release: the API's v2.15.0 changes are all on surfaces the MCP does not wrap
(Postgres wire protocol DECIMAL→NUMERIC reporting and Dremio federation
pushdown, the Gradio UI, the demo stack) plus internal compiler fixes (HAVING
filters on period-over-period metrics are now applied; clearer errors for
incompatible-artefact combinations), so no MCP tool is added or changed. The
bump keeps the MCP's `major.minor` aligned with the API, which the startup
compatibility check requires.

## [2.14.0] — 2026-06-16

Tracks OrionBelt Semantic Layer API **v2.14.0**, which adds **Artefacts
Composability Resolution (ACR)** — a `composables` endpoint that, for the query
built so far, reports which other artefacts can still be added and yield a
valid, fanout-free result. This release wraps that endpoint as an MCP tool.
(The API skipped a public v2.13; the MCP version tracks the API.)

### Added

- **`find_composables` tool** (model-discovery, run-only). Given an anchor —
  an in-progress query (`query_json`) or one or more named artefacts
  (`anchors`, optionally narrowed by `anchor_type`) — returns the directly
  composable `dimensions`, `measures`, and `metrics`, plus the `cflMeasures` /
  `cflMetrics` combinable only through the Composite Fact Layer. Routes to the
  session-scoped `POST/GET /v1/sessions/{id}/models/{mid}/composables` in
  multi-model mode and the top-level `/v1/composables` shortcut in single-model
  mode. ACR reuses the planner's join-graph reachability, so anything reported
  is guaranteed to compile.

## [2.12.0] — 2026-06-14

Tracks OrionBelt Semantic Layer API **v2.12.0**, which gates every `/v1/*`
endpoint behind authentication when the API runs with `AUTH_MODE=api_key`.
This release teaches the MCP to authenticate so it keeps working once the API
turns auth on. Backward compatible: with no credential configured, behaviour
against an unauthenticated API (`AUTH_MODE=none`) is unchanged.

### Added

- **`API_KEY` setting.** When set, the credential is sent on every API request.
  Required only when the API runs with `AUTH_MODE=api_key`; leave unset for
  unauthenticated deployments.
- **`API_KEY_HEADER` setting** (default `X-API-Key`). The header the credential
  rides in; must match the API's `API_KEY_HEADER`. Set to `Authorization` (with
  a `Bearer ` value prefix) to use the API's bearer-token path instead.

### Changed

- **401/403 API responses raise an actionable error.** Authentication failures
  now point the operator at `API_KEY` / `API_KEY_HEADER` rather than surfacing a
  generic error.
- **Upgraded FastMCP to 3.4.x** (floor raised to `>=3.4,<4`), which pulls in
  Starlette 1.x. No code changes required — the middleware, tool, resource, and
  transport surfaces this server uses are unchanged.

## [2.11.0] — 2026-06-13

Tracks OrionBelt Semantic Layer API **v2.11.0**. Version-lockstep bump — no
tool signatures or response shapes change. The API release adds Dremio
federation filter pushdown, a cleaner federated catalog, and a federation
demo, alongside compiler fixes. All of these reach this MCP transparently
through the unchanged REST endpoints it delegates to.

### Changed

- **Compatibility raised to API v2.11.x.** The startup version gate (which
  requires a matching `major.minor`) now expects API `2.11.x`; running against
  `2.10.x` is no longer supported.

### Notes

- **Compiler correctness improvements flow through `execute_query`.** The API
  now supports multiple period-over-period offsets in a single query (e.g.
  MoM + YoY), fixes a cross-fact metric column leak, and resolves
  period-over-period on Dremio (reserved-word alias). These change the
  generated SQL only; the MCP relays results unchanged.
- **pgwire (Postgres wire protocol) changes are out of scope for this MCP.**
  The federated catalog and router updates target the BI-facing pgwire
  interface, which this MCP does not wrap.

## [2.10.0] — 2026-06-12

Tracks OrionBelt Semantic Layer API **v2.10.0**. Version-lockstep bump — no
tool signatures change. The API refactored the OBML ⇆ OSI converter into a
standalone optional `osi-orionbelt` package; the changes are transparent to
this MCP, which delegates conversion over the unchanged `/models/from-osi` and
`/models/{id}/osi` endpoints.

### Changed

- **Compatibility raised to API v2.10.x.** The startup version gate (which
  requires a matching `major.minor`) now expects API `2.10.x`; running against
  `2.9.x` is no longer supported.

### Notes

- **OSI conversion is now an optional API extra.** If the API is deployed
  without the converter (`pip install 'orionbelt-semantic-layer[osi]'`), the
  OSI endpoints return **503**; `load_model(osi_yaml=…)` and
  `export_model_to_osi` surface this as a clear `API error (503): OSI
  conversion is unavailable…` `ToolError`. The shipped API images bundle the
  converter, so this does not affect standard deployments.
- **OSI vendor-extension round-tripping** is now preserved at model, dataset,
  field, and measure levels, and OrionBelt/OSI-native payloads are retagged
  (`ORIONBELT`/`OSI`, legacy `COMMON`/`OBSL` still accepted). This changes only
  the *content* of OSI YAML passed through the conversion tools, which this MCP
  forwards verbatim.

## [2.9.0] — 2026-06-11

Tracks OrionBelt Semantic Layer API **v2.9.0**.

### Added

- **`export_model_to_osi` gained an `include_ontology` parameter.** When set,
  the export appends the OSI ontology document as a separate artefact (under an
  `--- OSI ONTOLOGY ---` heading) alongside the unchanged core-spec OSI YAML,
  surfacing the new `ontology_yaml` and `ontology_validation` response fields.
- **`describe_model` now surfaces `defaultLocale`** from the model's
  `settings.defaultLocale` (BCP-47 tag driving result value formatting),
  rendered in the SETTINGS block next to `defaultTimezone`.

### Changed

- Bumped the required API version to **2.9.x** (the startup compatibility gate
  matches on major.minor).

## [2.8.5] — 2026-06-09

### Changed

- **Constrained `get_model_diagram` `theme` to a `Literal` enum.** The parameter
  now accepts only the five built-in Mermaid themes (`default`, `dark`,
  `forest`, `neutral`, `base`) instead of a free-form string, so invalid themes
  are rejected at the input boundary and the constraint is published in the
  tool's JSON schema. Tightens schema rigor; no behavior change for valid
  callers (default remains `default`).

### Documentation

- Corrected the advertised tool counts to **14** (single-model) / **18**
  (multi-model), and clarified that 19 distinct tools exist in total with the
  active subset selected by API mode.
- Trimmed trailing whitespace flagged by `git diff --check`.

### Tooling

- Added `scripts/setup-hooks.sh` to install the pre-commit `ruff` format/check
  hook (it was referenced in the README but missing from the repo).

## [2.8.4] — 2026-06-08

### Fixed

- **Tightened load_model docstring to reduce semantic overlap.** Simplified
  the docstring to focus on action and source choice, moving OBML structure
  details to the model argument. Removed reference to "OBML schema and full
  specification" that caused confusion with get_obml_reference.

## [2.8.3] — 2026-06-08

### Fixed

- **Further tool description confusability reduction.** Removed additional
  cross-references to sibling tools that were causing selection errors:
  - `execute_query`: Removed mentions of `get_json_schema`, `describe_model`,
    and `get_example` from main description
  - All model_id args: Changed "id from load_model" to "a loaded model's id"
    across 11 tools to prevent misdirection to `load_model`

## [2.8.2] — 2026-06-08

### Fixed

- **Tool description cross-references causing misdirection.** Removed imperative
  references to other tools from descriptions and error messages that were
  causing LLMs to incorrectly route to referenced tools instead of the intended
  one. Changes:
  - `load_model`: Removed "Call get_json_schema()" and "get_obml_reference()"
    imperatives from description
  - `get_obml_reference`: Removed "IMPORTANT: Call this tool BEFORE" directive
  - Error messages: Replaced "Call load_model" with non-imperative phrasing
  - Tool descriptions: Changed "call this after load_model" to "use this after
    loading a model"

## [2.8.1] — 2026-06-06

### Changed

- **Tool consolidation to cut context bloat and tool-choice noise.** Two pairs
  of tools collapsed into one each; no API change (still aligned with OrionBelt
  Semantic Layer API 2.8). The underlying behaviours are unchanged — only the
  exposed tool surface shrank.
  - **`list_artefacts` merged into `find_artefacts`.** `find_artefacts` now
    takes an optional `query`: with `query` it does the fuzzy ranked search as
    before; without `query` it does the exact, deterministic enumeration that
    `list_artefacts` used to (no args → every artefact; `kind` → that whole
    kind; `name` → that exact artefact). `name` is accepted in the enumeration
    mode and ignored when `query` is set.
  - **`load_model_from_osi` merged into `load_model`.** `load_model` now takes
    an optional `osi_yaml`: pass `model` (OBML JSON) **or** `osi_yaml` (OSI
    YAML, converted to OBML server-side). The two are mutually exclusive, and
    `osi_yaml` cannot be combined with `extends`/`inherits` (a `ToolError`
    spells this out).

### Removed

- **`list_artefacts` and `load_model_from_osi` tools** — subsumed by
  `find_artefacts` and `load_model` respectively (see above). Callers using the
  old names should switch: `list_artefacts(kind, name)` →
  `find_artefacts(kind=…, name=…)` (omit `query`);
  `load_model_from_osi(osi_yaml)` → `load_model(osi_yaml=…)`.

## [2.8.0] — 2026-06-02

### Added

- **`load_model_from_osi` tool.** Loads a model from an Open Semantic
  Interchange (OSI) YAML string: the API converts it to OBML server-side and
  loads it into the session, returning a `model_id`. Surfaces the OSI → OBML
  conversion warnings and advisory OSI-schema validation alongside the standard
  model-load summary. Wraps `POST /v1/sessions/{id}/models/from-osi`
  (multi-model mode; always-on bucket, like `load_model`).
- **`export_model_to_osi` tool.** Exports a loaded model as OSI YAML, with
  optional `model_name` / `model_description` / `ai_instructions` overrides.
  Wraps `GET /v1/sessions/{id}/models/{mid}/osi` (multi-model mode; run-time
  bucket). These restore the model-centric OSI round-trip foreshadowed when the
  stateless `convert_osi_to_obml` / `convert_obml_to_osi` tools were removed in
  2.7.x — now backed by dedicated, session-aware API endpoints.

### Changed

- **Aligned with OrionBelt Semantic Layer API v2.8.0**, which adds the
  session-scoped OSI load/export endpoints.
- **Trimmed the `load_model` and `run_batch` tool descriptions.** Dropped the
  large inline OBML example and duplicated spec details from `load_model`
  (pointing to `get_json_schema("obml")` / `get_obml_reference()` instead) and
  condensed `run_batch`'s prose — both were among the largest token consumers in
  the tool surface. The two non-obvious `load_model` gotchas (joins live inside
  each dataObject; they reference OBML column names) are retained.

## [2.7.9] — 2026-06-01

### Changed

- **`get_json_schema` is now available in the run phase too.** Moved it from the
  design-only bucket to the always-on bucket, so it is listed in both the design
  and run phases — agents need the QueryObject schema to author `execute_query`
  payloads while a model is loaded.
- **Trimmed `execute_query`'s description.** Dropped the two inline query
  examples in favour of a concise pointer: `get_json_schema("query")` for the
  schema, `describe_model` for valid names, and `get_example` for worked queries.

## [2.7.8] — 2026-06-01

### Changed

- **`execute_query` now takes a single `query_json` argument** (a complete
  QueryObject as a JSON string, **required**) instead of the per-shape
  convenience params. Removed `dimensions`, `measures`, `fields`, `distinct`,
  `where`, `having`, `order_by`, `limit`, `offset`, `dimensions_exclude`,
  `coalesce_dimensions`, and `use_path_names` — all expressible inside
  `query_json`, whose schema is available via `get_json_schema("query")`. Kept
  `model_id`, `dialect`, and the output params (`output_format`,
  `format_values`, `locale`, `timezone`), which are not part of the QueryObject.
  Dropped the now-unused `_build_query_object` / `_parse_json_param` helpers; the
  `write_query` prompt and integration docs were rewritten around `query_json`.

### Removed

- **`convert_osi_to_obml` and `convert_obml_to_osi` tools.** The OSI↔OBML
  `POST /v1/convert/*` endpoints remain on the API; the MCP no longer wraps
  them. (Model-centric `load_model_from_osi` / `export_model_to_osi` tools may
  return later, backed by dedicated API endpoints.) Surface: 17 → 15
  (single-model), 20 → 18 (multi-model).

## [2.7.7] — 2026-06-01

### Added

- **Restored the `get_json_schema(name)` tool** (`obml` / `query` JSON Schemas
  via `GET /v1/reference/schemas/{name}`). It was removed in 2.7.5 while the
  endpoint 500'd on non-editable installs; **API v2.7.10** now bundles the
  reference schemas into the wheel, so the endpoint works on PyPI / Docker /
  Cloud Run. Registered in the design-time bucket. Surface: 16 → 17
  (single-model), 19 → 20 (multi-model).

## [2.7.6] — 2026-06-01

### Fixed

- **`serverInfo.version` now reports this server's version, not FastMCP's.**
  `FastMCP(...)` was constructed without a `version`, so the `initialize`
  response advertised the FastMCP library version (e.g. `3.3.1`) instead of the
  MCP server's version. It now passes `version=__version__`, resolved once from
  the installed package metadata (`_package_version()`), which also deduplicates
  the three places that detected the version (User-Agent header, startup banner,
  API-compatibility check).

## [2.7.5] — 2026-05-31

### Removed

- **Eight tools dropped to slim the surface** (24 → 16 single-model, 27 → 19
  multi-model):
  - the entire **OBSQL** tool surface — `get_obsql_reference`, `compile_obsql`,
    `execute_obsql` (OBML + QueryObject remain the supported path);
  - the standalone compile/plan verbs — `compile_query`, `plan_query`
    (`execute_query` compiles and runs in one call);
  - reference helpers `list_references` and `get_json_schema` (`get_obml_reference`
    remains);
  - `get_model_schema` — redundant with `describe_model`.

  The `obsql://reference` resource and `write_obsql_query` prompt are now
  orphaned (no OBSQL tool consumes them) — flagged for follow-up.

### Changed

- **Renamed two RDF tools for clarity:** `get_graph` → `get_model_graph`,
  `sparql_query` → `query_model_graph_by_sparql`.
- **Unified the model-tool registration (internal refactor).** The two
  near-identical registration functions (`_register_single_model_tools` /
  `_register_multi_model_tools`) and the split `_register_execute_query_tool`
  collapsed into a single `_register_model_tools()`. Every model-scoped tool is
  now defined **once** with an optional `model_id`, normalized by
  `_resolve_model_id()`: ignored in single-model mode (one pre-loaded model),
  required at call time in multi-model mode (clear error if missing). Mode-only
  tools (`get_model` for single; `load_model` / `remove_model` / `list_models` /
  `run_batch` for multi) are registered conditionally. Net **−394 lines** in
  `server.py`.
  Note: in multi-model mode `model_id` now appears as an *optional* field in each
  tool's input schema (it was a required positional); it is still enforced at
  call time. MCP clients call tools by name, so argument order is unaffected.

## [2.7.4] — 2026-05-31

### Changed

- **Discovery cluster collapsed into `list_artefacts` + `find_artefacts`.**
  The six artefact tools `list_dimensions` / `list_measures` / `list_metrics`
  and `get_dimension` / `get_measure` / `get_metric` are replaced by a single
  `list_artefacts(kind?, name?)` verb, split from search on a real semantic
  boundary:
  - `list_artefacts` — **exact, deterministic, complete**. No args → every
    artefact; `kind` → that kind's full set; `name` → that exact artefact.
    Always returns full records (artefact definitions are small, so list and
    single-name lookup are the same shape at different cardinality — a separate
    `get_*` is unnecessary).
  - `find_artefacts(query, kind?)` — **fuzzy, ranked search** for "I don't
    know the exact name". Its old `types: list[str]` argument is now a single
    `kind` enum.
  The agent knows which it holds (complete set vs. ranked candidates) from the
  verb it chose. `explain_artefact` (lineage), `describe_model` (model-level
  overview), and `list_examples` / `get_example` (canned queries, not model
  artefacts) are intentionally **not** folded in. Net tool count drops by 5.

### Added

- **Design-time vs run-time tool phase switching (Option A).** The tool
  surface **swaps** between two phase-scoped sets as the model lifecycle
  moves load → query → unload, using three buckets:
  - **always** (`load_model`, `remove_model` — so a second model can be loaded
    mid-session; plus `run_batch`, the self-contained one-shot, which needs no
    prior session state) — listed in both phases;
  - **design-only** (references, `get_json_schema`, `list_dialects`,
    converters) — listed only before a model is loaded, and **hidden** in the
    run phase so authoring tools don't pollute the query surface;
  - **run-only** (`compile_query`, `execute_query`, `describe_model`,
    `list_artefacts`, introspection, …) — listed only once a model is loaded.

  Design phase shows always + design-only; run phase shows always + run-only
  (a swap, not additive). Single-model mode is permanently run-time
  (model pre-loaded). The phase is derived from explicit loaded-model state,
  not hidden per-connection state, so it stays stateless-clean. Implemented
  via a `PhaseMiddleware` that filters `tools/list` and guards `tools/call`.
- **Structured "no model loaded" guard.** Invoking a run-time verb while in
  the design phase returns a structured error steering the host to call
  `load_model` and re-list, instead of an opaque downstream failure.
- **Unified capability gating (orthogonal to phase).** `execute_query` /
  `execute_obsql` are now **always registered** and filtered out of
  `tools/list` (and refused at call time with a structured error) when the
  server is configured compile-only (`query_execute: false`), rather than
  being conditionally registered. The mechanism is a general
  capability-flag → resolver registry (`_TOOL_CAPABILITY` /
  `_CAPABILITY_RESOLVERS`) composed into `PhaseMiddleware`, so future
  "server can't do X here" flags drop in without touching registration. A
  verb is visible only if its phase is active **and** its capability is
  enabled.
- **Explicit re-list signal on lifecycle transitions.** `load_model`
  (design → run) and `remove_model` (run → design, when no models remain)
  now append a signal prompting the agent to re-discover the changed tool
  surface — the plan-preferred pull mechanism under the stateless spec
  (push `notifications/tools/list_changed` is unreliable there). The spec
  `ttlMs` / `cacheScope` cache hints (SEP-2549, final 2026-07-28) are
  deferred: FastMCP's `on_list_tools` hook exposes only the tool sequence,
  not the result envelope, and the fields are still a release candidate.

### Changed

- **`describe_model` and `load_model` now surface the server-resolved
  effective dialect and timezone** as data (an `EFFECTIVE (server-resolved)`
  block / summary lines). This preserves the three agent-relevant fields
  the removed `get_settings` tool used to expose (`dialect.effective`,
  `timezone.effective`; the model's `defaultNumericDataType` was already
  shown). Best-effort: omitted silently if `/settings` is unavailable.
- **Upgraded FastMCP 3.2.4 → 3.3.1** (dependency floor raised to
  `fastmcp>=3.3,<4`). The middleware hooks the phase surface relies on
  (`on_list_tools`, `on_call_tool`) are unchanged across the bump.

### Removed

- **`get_settings` MCP tool.** A thin pass-through wrapper over the
  `GET /v1/settings` API endpoint with no added value, mirroring the
  existing decision to leave `POST /v1/cache/sweep`,
  `POST /v1/cache/clear`, `POST /v1/heartbeat`, and `GET /v1/cache/stats`
  unwrapped. Tool count drops by one in every mode. The settings endpoint
  (modes, TTL, dialect/timezone resolution, oneshot batch limits, and the
  cache configuration summary) remains available directly on the API.

## [2.7.3] — 2026-05-30

### Removed

- **`heartbeat` and `get_cache_stats` MCP tools.** Both were thin
  pass-through wrappers over the `POST /v1/heartbeat` and
  `GET /v1/cache/stats` API endpoints with no added value, mirroring the
  existing decision to leave `POST /v1/cache/sweep` and
  `POST /v1/cache/clear` unwrapped. The `HEARTBEAT_AUTH_TOKEN` env var
  (only consumed by the removed `heartbeat` tool) is dropped as well.
  Tool count drops by two in every mode. The freshness-cache endpoints
  remain available directly on the API; the cache configuration summary
  (including heartbeat-endpoint status) is still surfaced by the server
  config tool.

## [2.7.2] — 2026-05-26

### Fixed

- **`UNKNOWN_PROPERTY` errors from API v2.7.2 now render as structured
  `code: message` lines instead of a raw JSON dump.** API v2.7.2 rejects
  unknown OBML / QueryObject properties with a top-level
  `{message, errors, warnings}` envelope — no `detail` wrapper. The MCP's
  `_parse_error_detail` previously fell through to `response.text` for
  that shape, so the LLM saw raw JSON. The parser now promotes the body
  itself as the detail dict when `detail` is absent and `errors` is a
  top-level list, and the existing nested-errors formatter renders it
  the same way as `ResolutionError` / OBSQL translation errors.

### Added

- **`UNKNOWN_PROPERTY` documented in the debug error-code reference**
  (`get_debug_validation_codes`) with a fix pointer to
  `get_json_schema()` for the real field names. Common culprits called
  out: typos (`filtter:` vs `filter:`), snake_case vs camelCase
  mix-ups, fields that moved between versions.

### Compatibility

- **Aligned with OrionBelt Semantic Layer API v2.7.2.** The strict
  same-major+minor startup check accepts any v2.7.x ↔ v2.7.y pair, so
  MCP v2.7.0 also connects to API v2.7.2 — this release is the narrative
  alignment + the error-rendering fix that makes the new
  `UNKNOWN_PROPERTY` code legible.

## [2.7.0] — 2026-05-25

### Changed

- **Version aligned with OrionBelt Semantic Layer API v2.7.0.** The
  strict same-major+minor startup check (introduced in v2.6.1) means
  MCP v2.6.x cannot connect to API v2.7.0 — bumping to 2.7.0 restores
  compatibility. No functional changes to MCP itself: the new API
  features in v2.7.0 (`exists` / `nonexists` filter operators) ride
  through the existing QueryObject forwarding path unchanged.

### Notes

- API v2.7.0 removed the deprecated `MODEL_FILE` env var; MCP never
  referenced it, so no MCP-side change is needed. Deployments setting
  `MODEL_FILE` should migrate to `MODEL_FILES=<path>` on the API side.

## [2.6.1] — 2026-05-24

### Changed

- **Startup version check is now semver-aware and strict on major/minor.**
  Same-major+minor pairs are accepted regardless of patch (e.g. MCP 2.6.0
  against API 2.6.1 or 2.6.5 starts silently), but any major or minor
  mismatch now exits with a clear error instead of merely warning. This
  prevents the server from silently starting against an API that does
  not implement the features it depends on.

## [2.6.0] — 2026-05-23

### Added

- **OSI input validation surfacing** in `convert_osi_to_obml`. The API
  v2.6.0 `/v1/convert/osi-to-obml` response now carries an
  `input_validation` block (OSI input checked against the vendored OSI
  v0.2 schema before conversion); the tool renders schema errors and
  semantic warnings as advisory text alongside the existing output-side
  `validation` block. Legacy OSI v0.1 inputs still convert via the
  upstream compat shim — any `input_validation` issues there surface as
  advisory only.
- **Window-metric rendering** in `describe_model` and `list_metrics`.
  The new OBML `type: window` metrics (rank, dense_rank, row_number,
  ntile, lag, lead, first_value, last_value) pretty-print
  `windowFunction`, `measure`, `partitionBy`, `orderDirection`
  (non-default only), `offset`, `buckets`, `defaultValue`, and
  `timeDimension` so LLMs and humans see the full metric definition at
  a glance.
- **`partitionBy` rendering on cumulative metrics** — the new v2.6.0
  per-dimension partitioning for running/rolling/grain-to-date metrics
  (e.g. moving averages per country) is surfaced in the cumulative
  one-line summary.
- **Two-column statistical aggregate columns** rendered in
  `describe_model` and `list_measures`. Measures using the new
  statistical aggregates `corr`, `covar_pop`, `covar_samp`,
  `regr_slope`, `regr_intercept` carry ordered column references, and
  the rendered output now shows `columns: [DataObj.Col, DataObj.Col]`
  so the order (significant in the compiled SQL) is visible.

### Changed

- Version bumped to 2.6.0 (aligned with OrionBelt Semantic Layer API
  2.6.0).
- OrionBelt Semantic Layer badge updated to 2.6.

### Notes

- All new behaviors are **forward-compatible**: tools read the new
  response fields defensively and stay silent when run against
  pre-v2.6.0 servers, so no observable change for v2.5.0 deployments.
- Reference content fetched via `get_obml_reference` (statistical
  aggregations list, dialect-coverage matrix, window-metric examples,
  `partitionBy` semantics) flows through automatically from the live
  API — no MCP-side hardcoding.
- `compile_obsql` / `execute_obsql` accept the new aggregations and
  metric type by pass-through; unsupported aggregation/dialect
  combinations raise `UNSUPPORTED_AGGREGATION_FOR_DIALECT` at compile
  time, formatted cleanly by the existing structured-error path.
- Upstream env-var rename `MODEL_FILE` → `MODEL_FILES` is server-side
  only — this MCP doesn't set the variable and continues to auto-detect
  single-model vs multi-model mode at startup.

---

## [2.5.0] — 2026-05-22

### Changed

- Version bumped to 2.5.0 (aligned with OrionBelt Semantic Layer API 2.5.0).
- OrionBelt Semantic Layer badge updated to 2.5.

### Notes

- No MCP code changes. API v2.5.0 introduces the PostgreSQL wire-protocol
  surface (port 5432) for BI tools (Tableau, DBeaver, Superset, Power BI,
  `psql`, Dremio as a Postgres source) and the supporting Tableau / pgjdbc
  end-to-end compatibility work. The pgwire surface is independent of the
  REST API this MCP delegates to — no new endpoints, no shape changes to
  endpoints the MCP consumes.
- Server-side improvements that flow through to existing tools without
  client changes:
  - `compile_query` / `execute_query`: CFL planner now joins tables
    referenced by measure-filter expressions, fixing a "missing
    FROM-clause entry" 500 on measures like `Electronics Sales` filtered
    on a sibling dim table.
  - `execute_query`: richer type hints when the API runs against ADBC
    Postgres (NUMERIC / MONEY / INTERVAL surfaced as `number` /
    `datetime` instead of `string`).
  - `compile_obsql` / `execute_obsql`: Tableau-style
    `HAVING (COUNT(1) > 0)` tautology is silently dropped and
    `CAST(col AS …)` wrappers in SELECT / ORDER BY are unwrapped to the
    underlying column.

---

## [2.4.0] — 2026-05-15

### Added
- **OBSQL natural SQL surface** — new tools wrap the v2.4.0 OBSQL endpoints
  so LLMs (and humans) can express queries as BI-style SQL against the
  model's virtual table instead of building a `QueryObject` JSON:
  - **`compile_obsql(sql, dialect?)`** — POST
    `/v1/sessions/{sid}/query/semantic-ql/compile` (multi-model) or
    `/v1/query/semantic-ql/compile` (single-model).  Returns compiled SQL
    plus the translated `QueryObject` and explain plan.  Surface supports
    `SELECT … FROM <model>`, `WHERE`, `HAVING`, `GROUP BY`, `ORDER BY …
    [NULLS FIRST|LAST]`, `LIMIT`, `OFFSET`, and `WITH ROLLUP | WITH CUBE`.
    `SELECT` without `FROM` resolves to the implicit model.
  - **`execute_obsql(sql, dialect?, output_format?, format_values?, locale?,
    timezone?)`** — same as above but compiles AND executes.  Registers
    only when `QUERY_EXECUTE=true` on the API
- **`get_obsql_reference()` tool** — GET `/v1/reference/obsql`.  Returns
  the full OBSQL grammar with examples.  Mode-independent.  Cached
- **`list_references()` tool** — GET `/v1/reference`.  Lists all
  reference documents (markdown + JSON schemas) published by the API
- **`get_json_schema(name)` tool** — GET `/v1/reference/schemas/{name}`.
  Returns the raw JSON Schema for `obml` (model documents) or `query`
  (QueryObject) so callers can validate documents locally
- **`obsql://reference` resource** — same content as `get_obsql_reference`,
  exposed as an MCP resource
- **`write_obsql_query` prompt** — surfaces the OBSQL reference for
  authoring agents that prefer SQL over JSON QueryObjects
- **`UNSUPPORTED_GROUPING` / `UNSUPPORTED_SQL_FEATURE` error codes** —
  documented in the `debug_validation` prompt.  `UNSUPPORTED_GROUPING`
  fires when the dialect (e.g. MySQL) cannot compile `WITH CUBE` /
  `WITH ROLLUP`; `plan_query` returns it as a structured warning
  instead of a 4xx.  `UNSUPPORTED_SQL_FEATURE` fires for OBSQL
  constructs the translator rejects (JOIN, CTE, subquery, UNION,
  window function, `SELECT *`, raw-mode with trailing
  `WITH ROLLUP`/`WITH CUBE`)
- **Structured-error context decoration** — `_parse_error_detail` now
  appends `aggregation=…, dialect=…` (or `grouping=…, dialect=…`) to
  the surfaced ToolError message when the API returns those structured
  fields, and joins nested `errors[].{code, message}` lists onto the
  detail line so the LLM sees the full context without parsing JSON
- **Determinism & caching notes** — `write_query` prompt documents the
  v2.4.0 cache-determinism behaviour: queries with `limit` and no
  `order_by` are auto-ordered by all dimensions / raw fields, and SQL
  containing `RAND()` / `NOW()` / `CURRENT_DATE` / `TABLESAMPLE` is
  excluded from the cache (surfaces as
  `ttl_source = "no_cache:non_deterministic_sql"`)

### Changed
- Version bumped to 2.4.0 (aligned with OrionBelt Semantic Layer API 2.4.0)
- OrionBelt Semantic Layer badge updated to 2.4
- Mode-independent tool count: 7 → 10 (+`get_obsql_reference`,
  `list_references`, `get_json_schema`)
- Multi-model tool count: 30 → 33 (+`compile_obsql`; +`execute_obsql`
  when `QUERY_EXECUTE=true` brings it to 35)
- Single-model tool count: 27 → 30 (+`compile_obsql`; +`execute_obsql`
  when `QUERY_EXECUTE=true` brings it to 32)

---

## [2.3.0] — 2026-05-10

### Changed

- Tested against OBSL v2.3.0; no client changes required.

## [2.2.1] — 2026-05-09

### Changed

- Version bumped to 2.2.1 (aligned with OrionBelt Semantic Layer API 2.2.1). No MCP code changes — this release tracks the API's bundled demo model rewrite and ER diagram fixes.

## [2.2.0] — 2026-05-05

### Added (post-2.2.0 follow-up: freshness cache)
- **`get_cache_stats` tool** — GET `/v1/cache/stats`: backend
  (``noop``/``file``/…), entry count, total / max size, hit-rate, oldest
  entry, next sweep time, tracked physical tables, and heartbeat
  invalidation totals.  Mode-independent
- **`heartbeat` tool** — POST `/v1/heartbeat` with bearer auth: notify the
  API that a physical table was refreshed; the cache invalidates every
  entry that depends on it.  Requires ``HEARTBEAT_AUTH_TOKEN`` env var on
  the MCP server (forwarded as ``Authorization: Bearer …``)
- **`plan_query` / `list_examples` / `get_example` in single-model mode** —
  these tools now register in single-model mode too (uses the new
  `/v1/query/plan`, `/v1/examples`, `/v1/examples/{name}` shortcut routes
  on the API)
- **`compile_query` physical tables** — output now includes
  ``-- Physical tables: …`` (DATABASE.SCHEMA.CODE refs) when the API
  surfaces ``physical_tables`` in the response.  ``execute_query`` already
  passes through raw JSON, so the new ``cached`` / ``cached_at`` /
  ``ttl_seconds`` / ``ttl_source`` / ``ttl_limiting_table`` fields appear
  automatically
- **`HEARTBEAT_AUTH_TOKEN` env var** on the MCP server, paired with the
  API's matching env

### Added
- **`run_batch` tool** — POST `/v1/oneshot/batch`: load (or reference) one
  OBML model and run N independent queries in parallel in a single round
  trip.  Stable result ordering by caller-provided id (auto-assigned
  `q0`/`q1`/… when omitted).  Per-query and batch-level timeouts honoured.
  ``fail_fast`` cancels the rest on first failure; default is partial
  failure with per-query ``status: ok|error|cancelled``
- **`plan_query` tool** — POST `/v1/sessions/{sid}/query/plan`: planner's
  understanding of a query (planner reason, physical tables, join path,
  filter count, would-compile flag) without compiling SQL or executing.
  Opt-in ``include_database_explain=true`` runs warehouse ``EXPLAIN`` and
  surfaces the raw output; failures emit ``DATABASE_EXPLAIN_FAILED``
  warnings without dropping the OBSL plan
- **`list_examples` / `get_example` tools** — GET
  `/v1/sessions/{sid}/models/{mid}/examples` (with optional ``intent``
  filter) and ``…/examples/{name}``.  Surfaces canonical example queries
  authored alongside the model with intent tags and a compiled SQL
  preview
- **`load_model` dedup + health** — new ``dedup`` argument (default
  ``True``) reuses an existing ``model_id`` when identical OBML content is
  already loaded in the session; the response now surfaces ``model_load``
  (``fresh`` | ``reused``) and a structural ``health`` block (status, join
  count, orphan dataObjects, fan-trap risks, unreachable dimensions)
- **Structured warnings** — ``compile_query``, ``load_model``, and
  ``plan_query`` render the new
  ``{code, severity, message, path, hint, context}`` shape; legacy plain
  strings still render unchanged
- **Fuzzy `find_artefacts`** — output now splits exact / synonym matches
  and surfaces fuzzy near-miss candidates (with score + reason) when no
  exact or synonym hit is found
- **`get_settings` oneshot batch limits** — surfaces ``max_queries``,
  ``max_parallelism``, per-query timeout, and batch timeout when the
  ``/v1/settings`` response includes ``oneshot_batch``

### Changed
- Version bumped to 2.2.0 (aligned with OrionBelt Semantic Layer API 2.2.0)
- OrionBelt Semantic Layer badge updated to 2.2
- Multi-model tool count: 25 → 30 (+`run_batch`, `plan_query`,
  `list_examples`, `get_example`, `get_cache_stats`, `heartbeat`)
- Single-model tool count: 22 → 27 (+`plan_query`, `list_examples`,
  `get_example`, `get_cache_stats`, `heartbeat`)

---

## [2.1.0] — 2026-04-26

### Added
- **Raw query mode (`fields`)** — `compile_query` and `execute_query` support a
  new `fields` parameter for un-aggregated physical column access via
  `select.fields` (e.g. `["Orders.OrderID", "Orders.CustomerName"]`), mutually
  exclusive with `dimensions`/`measures`
- **`distinct` parameter** — `compile_query` and `execute_query` support
  `distinct` to emit `SELECT DISTINCT` (raw mode only)
- **Execute query output formatting** — `execute_query` gains `output_format`
  (`"json"` or `"tsv"`), `format_values`, `locale`, and `timezone` parameters
  for controlling response format and locale-aware number/date rendering
- **Optional `dialect`** — `dialect` parameter on `compile_query` and
  `execute_query` is now optional (was `"postgres"` default); when omitted
  the API resolves via `model.settings.defaultDialect` → `DB_VENDOR` →
  `"postgres"`
- **`defaultDialect` in `describe_model`** — model settings section now
  surfaces the optional `defaultDialect` field
- **Filter operators** — `write_query` prompt documents 7 new filter
  operators: `regex`, `notregex`, `blank`, `notblank`, `length_eq`,
  `length_gt`, `length_lt`
- **`get_settings` enriched** — now surfaces dialect resolution chain
  (`model` / `env` / `effective`), timezone resolution chain (`model` /
  `host` / `database` / `effective`), and model settings block; in
  multi-model mode passes `session_id` so the API resolves the loaded
  model's settings automatically
- **Validation error codes** — `debug_validation` prompt updated with
  `INVALID_FILTER_VALUE` error code
- **Query prompt** — `write_query` prompt updated with Raw Mode, Execute
  Query Output Formatting, and Default Dialect documentation sections

### Changed
- Version bumped to 2.1.0 (aligned with OrionBelt Semantic Layer API 2.1.0)
- OrionBelt Semantic Layer badge updated to 2.1

---

## [2.0.1] — 2026-04-27

### Added
- **API version check** — startup compares MCP server version against API
  `/health` version and logs a warning on major or minor mismatch
- **`get_settings` version info** — now shows API version and API prefix
  from the `/v1/settings` response

---

## [2.0.0] — 2026-04-27

### Added
- **Role-playing dimensions (`via`)** — `describe_model` and `list_dimensions`
  now surface the optional `via` property on dimensions, showing which
  intermediate data object forces the join path
- **Coalesce dimensions** — `compile_query` and `execute_query` support a new
  `coalesce_dimensions` parameter to merge role-playing dimensions into a
  single output column via COALESCE (e.g.
  `[{"coalesce": ["SalesEmp", "PurchaseEmp"], "as": "Employee"}]`)
- **Validation error codes** — `debug_validation` prompt updated with
  `INVALID_VIA_DATA_OBJECT`, `MISSING_VIA`, `UNREACHABLE_REQUIRED_OBJECT`,
  `COALESCE_MISSING_ALIAS`, `DUPLICATE_COALESCE_ALIAS`,
  `COALESCE_ALIAS_COLLISION`, `COALESCE_TOO_FEW_MEMBERS`, and
  `COALESCE_TYPE_MISMATCH` error/warning codes
- **Query prompt** — `write_query` prompt updated with role-playing dimensions
  and coalesce dimensions documentation sections

### Changed
- Version bumped to 2.0.0 (aligned with OrionBelt Semantic Layer API 2.0.0)
- OrionBelt Semantic Layer badge updated to 2.0

---

## [1.8.0] — 2026-04-22

### Added
- **Grain override support** — `describe_model` and `list_measures` now
  surface per-measure `grain` overrides (mode, exclude, include, keepOnly)
  when returned by the API
- **Filter context support** — `describe_model` and `list_measures` now
  surface per-measure `filterContext` overrides (mode, exclude, include,
  keepOnly) when returned by the API
- **Explain plan** — `compile_query` output now shows `has_grain_overrides`
  and `has_filter_context` flags from the query explain plan
- **Validation error codes** — `debug_validation` prompt updated with
  `UNKNOWN_GRAIN_DIMENSION`, `UNKNOWN_FILTER_CONTEXT_FIELD`, and
  `GRAIN_NOT_SUBSET` error codes
- **Query prompt** — `write_query` prompt updated with grain override and
  filter context documentation section

### Changed
- Version bumped to 1.8.0 (aligned with OrionBelt Semantic Layer API 1.8.0)
- OrionBelt Semantic Layer badge updated to 1.8

---

## [1.3.0] — 2026-04-10

### Added
- **Semantic graph tools** (both modes):
  - `get_graph(model_id)` — returns OBSL-Core RDF as Turtle
    (`GET /v1/sessions/{id}/models/{mid}/graph` or `GET /v1/graph`)
  - `sparql_query(model_id, query)` — read-only SPARQL (SELECT / ASK)
    over the model graph (`POST /v1/sessions/{id}/models/{mid}/sparql`
    or `POST /v1/sparql`)
- **`validate_model` in single-model mode** — stateless validation via
  `POST /v1/validate` shortcut; previously only available in multi-model mode
- `vulture` added to dev dependencies for dead code detection

### Changed
- README tool counts updated to **23 tools (single-model)** /
  **25 tools (multi-model)**
- OrionBelt Semantic Layer badge updated to 1.3

## [1.2.1] — 2026-03-28

### Fixed
- Startup crash on missing package metadata (fallback to `"dev"` version string)
- Stale module-level state after shutdown — reset cached session ID and HTTP
  client so a second `main()` invocation starts cleanly
- Thread-safety hardening around session ID caching and HTTP client creation
- Code review follow-ups: input validation, error propagation, and
  additional test coverage

### Added
- Integration guides for OpenAI Agents SDK, LangChain, Google ADK, n8n,
  and CrewAI (`docs/integrations/`)
- Architecture diagram in `docs/assets/`
- MySQL and OrionBelt Semantic Layer 1.2 badges in README
- README documentation for dual-mode (single-model / multi-model) support

## [1.2.0] — 2026-03-20

### Added
- **Single-model mode** — auto-detected via `GET /v1/settings`
  (`single_model_mode: true`); the server registers a reduced tool set
  without `model_id` parameters and uses shortcut endpoints
  (`/v1/schema`, `/v1/query/sql`, `/v1/dimensions/...`, etc.)
- **Dynamic tool registration** — `_register_single_model_tools()` /
  `_register_multi_model_tools()` pick the right set at startup
- **Semantic features passthrough**:
  - Cumulative metrics (running total, rolling window, grain-to-date)
  - Period-over-Period (PoP) metrics (YoY / MoM / QoQ with `percentChange`,
    `difference`, `ratio`, `previousValue`)
  - Measure filters (leaf + nested AND/OR/NOT groups)
  - Ratio pattern via derived metrics referencing filtered measures
- Structured error handling with unsupported aggregation reporting
- OBML reference and dialect list now fetched from the API (cached) instead
  of hardcoded

### Changed
- `get_model` added in single-model mode (returns the original OBML YAML
  from `GET /v1/settings.model_yaml`); `load_model`, `remove_model`, and
  `list_models` are not registered in single-model mode

## [1.1.0] — 2026-03-17

### Added
- **`execute_query` tool** — compile and execute a query in one call,
  returning SQL plus result data (`POST /v1/sessions/{id}/query/execute`).
  Requires `QUERY_EXECUTE` on the API
- Flight SQL capability information surfaced via `get_settings`
- OBML language features: filter groups (nested AND/OR/NOT), qualified
  column references, description fields on artefacts, and `numClass`
  support
- README updated with `execute_query` documentation and Flight SQL notes

### Changed
- `execute_query` returns raw API JSON instead of reformatted output so
  clients get the full result shape

## [1.0.0] — 2026-03-16

### Added
- **API v1 support** — all endpoints now use `/v1/` prefix (aligned with API v1.0.0)
- **12 new tools** (22 total):
  - Model discovery: `get_model_schema`, `list_dimensions`, `get_dimension`,
    `list_measures`, `get_measure`, `list_metrics`, `get_metric`
  - Lineage & search: `explain_artefact`, `find_artefacts`, `get_join_graph`
  - Management: `remove_model`, `get_settings`
- **Query explain plan** — `compile_query` output now includes planner reasoning,
  base object selection, join decisions, and totals/CFL info
- **`sql_valid` warning** — `compile_query` flags potentially invalid SQL
- **BigQuery and DuckDB** dialects added to reference and prompt texts
- URL encoding for artefact names with spaces in discovery endpoints
- Guarded JSON parsing on all success API responses (`_parse_json` helper)

### Changed
- FastMCP dependency upgraded from `>=3.0` to `>=3.1`
- Dependency upper bounds added: `httpx<1`, `pydantic-settings<3`
- Classifier updated from Beta to Production/Stable
- README restructured with architecture overview, categorised tool tables
- CLAUDE.md updated with full 22-tool API mapping

## [0.7.0] — 2025-06-01

### Added
- `get_model_diagram` tool — Mermaid ER diagram generation
- `convert_osi_to_obml` and `convert_obml_to_osi` tools — OSI format conversion
- Synonym display in `describe_model` output

## [0.5.0] — 2025-05-15

### Added
- Initial release: thin MCP server delegating to OrionBelt Semantic Layer REST API
- 7 core tools: `get_obml_reference`, `load_model`, `validate_model`,
  `describe_model`, `compile_query`, `list_models`, `list_dialects`
- Auto-session management with expiry detection and retry
- Startup health check against API `/health` endpoint
- 3 prompts (`write_obml_model`, `write_query`, `debug_validation`) + 1 resource
- Thread-safe session and HTTP client management
- Prefect Horizon hosted deployment support
