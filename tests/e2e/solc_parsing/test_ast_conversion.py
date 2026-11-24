"""Every AST of the parsing test suite converts into the typed AST, in both flavors."""

import dataclasses
import json
import zipfile
from pathlib import Path

import pytest

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.fields import as_dict, get_list
from slither.solc_parsing.ast.load import convert_source_unit, is_compact_ast
from slither.solc_parsing.ast.nodes import JsonDict

COMPILE_DIR = Path(__file__).parent / "test_data" / "compile"


def _named_asts(archive: Path) -> list[tuple[str, JsonDict]]:
    """The ASTs stored in a crytic-compile export archive, with the name of their file."""
    with zipfile.ZipFile(archive) as zipped:
        export = json.loads(zipped.read(zipped.namelist()[0]))
    named: list[tuple[str, object]] = []
    for unit in export["compilation_units"].values():
        named += unit.get("asts", {}).items()
        named += [(path, source["ast"]) for path, source in unit.get("source_units", {}).items()]
    return [(Path(path).name, as_dict(ast, str(archive))) for path, ast in named]


@pytest.mark.parametrize("archive", sorted(COMPILE_DIR.glob("*.zip")), ids=lambda p: p.name)
def test_ast_converts(archive: Path) -> None:
    asts = _named_asts(archive)
    assert asts
    for _, ast in asts:
        unit = convert_source_unit(ast)
        children_key = "nodes" if is_compact_ast(ast) else "children"
        children = get_list(ast, children_key) if children_key in ast else []
        assert len(unit.nodes) == len(children)


def _flavor_pairs() -> list[tuple[Path, Path]]:
    """The archives of a source compiled by one solc version to both AST flavors."""
    pairs = []
    for compact in sorted(COMPILE_DIR.glob("*-compact.zip")):
        legacy = compact.with_name(compact.name.removesuffix("-compact.zip") + "-legacy.zip")
        if legacy.exists():
            pairs.append((compact, legacy))
    return pairs


# Fields that differ between two compilations of the same source (node ids, the absolute path),
# and inline assembly, kept as Yul JSON in the compact AST and as source text in the legacy AST
_UNCOMPARABLE_FIELDS = {
    "id",
    "referenced_declaration",
    "linearized_base_contracts",
    "base_functions",
    "function",
    "absolute_path",
    "exported_symbols",
    "yul",
    "operations",
}

_Node = n.ASTNode | n.SourceUnit | n.UsingForFunction | n.SymbolAlias


def _comparable(value: object) -> object:
    """The value with its comparable fields, and source locations without their file index."""
    if isinstance(value, list):
        return [_comparable(item) for item in value]
    if isinstance(value, str) and value.count(":") == 2 and value.replace(":", "").isdigit():
        return value.rsplit(":", 1)[0]
    if not isinstance(value, _Node):
        return value
    fields = {
        field.name: _comparable(getattr(value, field.name))
        for field in dataclasses.fields(value)
        if field.name not in _UNCOMPARABLE_FIELDS
    }
    return type(value).__name__, fields


@pytest.mark.parametrize(
    ("compact", "legacy"),
    _flavor_pairs(),
    ids=[compact.name.removesuffix("-compact.zip") for compact, _ in _flavor_pairs()],
)
def test_ast_flavors_convert_to_the_same_tree(compact: Path, legacy: Path) -> None:
    compact_asts = dict(_named_asts(compact))
    legacy_asts = dict(_named_asts(legacy))
    assert compact_asts.keys() == legacy_asts.keys()
    for name, ast in compact_asts.items():
        expected = _comparable(convert_source_unit(ast))
        assert _comparable(convert_source_unit(legacy_asts[name])) == expected, name
