# SPDX-FileCopyrightText: RALFORION d.o.o.
#
# SPDX-License-Identifier: Apache-2.0

"""The ® appears only in the notice that says where the mark is registered.

OrionBelt is an EU trade mark only (EUTM 019338987), and the register lists two
owners. A bare ® on a page read worldwide claims more than that.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
SERVER = ROOT / "server.py"


def test_the_readme_says_where_the_mark_is_registered():
    readme = README.read_text(encoding="utf-8")
    assert (
        "OrionBelt® is a trademark registered in the European Union "
        "(EUTM 019338987), owned by Ralf Becher and RALFORION d.o.o."
    ) in readme
    assert readme.count("®") == 1, "every ® in the README needs that notice"


def test_the_server_sends_no_registration_mark():
    """Tool descriptions and results reach clients everywhere and have no room for
    the notice, so no string in server.py holds a ® (escaped or not; comments may)."""
    offenders = [
        f"server.py:{node.lineno}"
        for node in ast.walk(ast.parse(SERVER.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "®" in node.value
    ]
    assert not offenders, f"® in the server: {offenders}"
