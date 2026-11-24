"""Every AST of the parsing test suite converts into the typed AST, in both flavors."""

import json
import zipfile
from pathlib import Path

import pytest

from slither.solc_parsing.ast.fields import as_dict, get_list
from slither.solc_parsing.ast.load import convert_source_unit, is_compact_ast
from slither.solc_parsing.ast.nodes import JsonDict

COMPILE_DIR = Path(__file__).parent / "test_data" / "compile"


def _asts(archive: Path) -> list[JsonDict]:
    """The ASTs stored in a crytic-compile export archive."""
    with zipfile.ZipFile(archive) as zipped:
        export = json.loads(zipped.read(zipped.namelist()[0]))
    asts: list[JsonDict] = []
    for unit in export["compilation_units"].values():
        asts += unit.get("asts", {}).values()
        asts += [source["ast"] for source in unit.get("source_units", {}).values()]
    return [as_dict(ast, str(archive)) for ast in asts]


@pytest.mark.parametrize("archive", sorted(COMPILE_DIR.glob("*.zip")), ids=lambda p: p.name)
def test_ast_converts(archive: Path) -> None:
    asts = _asts(archive)
    assert asts
    for ast in asts:
        unit = convert_source_unit(ast)
        children_key = "nodes" if is_compact_ast(ast) else "children"
        children = get_list(ast, children_key) if children_key in ast else []
        assert len(unit.nodes) == len(children)
