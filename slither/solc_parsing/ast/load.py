"""Conversion of a solc JSON AST, in either flavor, into the typed AST."""

from slither.solc_parsing.ast import compact, legacy
from slither.solc_parsing.ast.nodes import JsonDict, SourceUnit


def is_compact_ast(raw: JsonDict) -> bool:
    return "nodeType" in raw


def convert_source_unit(raw: JsonDict) -> SourceUnit:
    if is_compact_ast(raw):
        return compact.convert_source_unit(raw)
    return legacy.convert_source_unit(raw)
