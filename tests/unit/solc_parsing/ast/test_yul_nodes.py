"""Conversion of solc's compact Yul AST into the typed Yul AST: every inline assembly of the
parsing corpus converts, and the typed nodes hold what solc's JSON holds."""

import dataclasses
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from slither.solc_parsing.ast import yul_nodes as y
from slither.solc_parsing.ast.compact import convert_yul_block

CORPUS = Path(__file__).resolve().parents[3] / "e2e" / "solc_parsing" / "test_data" / "compile"
ZIPS = sorted(
    p
    for p in CORPUS.glob("*-compact.zip")
    if p.name.startswith(("yul", "assembly")) and "-0.4." not in p.name and "-0.5." not in p.name
)

# solc's JSON key for each typed field
_KEYS = {
    "function_name": "functionName",
    "variable_names": "variableNames",
    "return_variables": "returnVariables",
    "hex_value": "hexValue",
}


def _inline_assemblies(ast: Any) -> list[dict[str, Any]]:
    if isinstance(ast, list):
        return [found for item in ast for found in _inline_assemblies(item)]
    if not isinstance(ast, dict):
        return []
    if ast.get("nodeType") == "InlineAssembly" and "AST" in ast:
        return [ast["AST"]]
    return [found for value in ast.values() for found in _inline_assemblies(value)]


def _as_json(node: Any) -> Any:
    """The typed node as solc's JSON, with only the keys the typed AST keeps."""
    if isinstance(node, list):
        return [_as_json(item) for item in node]
    if not isinstance(node, y.YulNode):
        return node
    raw: dict[str, Any] = {"nodeType": type(node).__name__}
    for field in dataclasses.fields(node):
        value = getattr(node, field.name)
        if value is None or value == []:
            continue
        raw[_KEYS.get(field.name, field.name)] = _as_json(value)
    if isinstance(node, y.YulCase) and node.value is None:
        raw["value"] = "default"
    return raw


# solc's keys the typed AST drops: the Yul types (always empty in inline assembly) and the
# locations in the optimized code
_DROPPED = {"type", "nativeSrc"}


def _kept(raw: Any) -> Any:
    """raw without the keys the typed AST drops, nor empty values"""
    if isinstance(raw, list):
        return [_kept(item) for item in raw]
    if not isinstance(raw, dict):
        return raw
    return {
        key: _kept(value)
        for key, value in raw.items()
        if key not in _DROPPED and value not in (None, [], "")
    }


@pytest.mark.parametrize("archive", ZIPS, ids=[p.name for p in ZIPS])
def test_compact_yul_converts_without_loss(archive: Path) -> None:
    with zipfile.ZipFile(archive) as z:
        exported = json.loads(z.read(z.namelist()[0]))
    # The ASTs are nested differently across crytic-compile export versions
    assemblies = _inline_assemblies(exported)
    assert assemblies, archive.name
    for raw in assemblies:
        typed = _as_json(convert_yul_block(raw))
        assert _kept(raw) == typed
