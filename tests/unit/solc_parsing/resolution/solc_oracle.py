"""
solc as the oracle of name resolution.

check_against_solc runs the resolver on solc ASTs twice:

- as is, in verify mode: every name solc resolved (referencedDeclaration) must be the one the
  scope graph lookup finds;
- with the references removed, as in the legacy AST of solc < 0.4.12: the resolver must find
  the references solc found.

It also checks that the names visible at the top level of each source unit are solc's
exportedSymbols.
"""

import json
import re
import subprocess
from typing import Literal

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.load import convert_source_unit
from slither.solc_parsing.resolution.resolver import Resolver, walk
from slither.solc_parsing.resolution.scope_graph import DeclKind, ScopeGraph

Exports = Literal["exact", "subset", "none"]

Reference = n.Identifier | n.IdentifierPath | n.UserDefinedTypeName | n.MemberAccess


def split_sources(text: str) -> dict[str, str]:
    """The sources of a solc isoltest file, without its expectations"""
    body = re.split(r"^// (?:----|====)\s*$", text, flags=re.MULTILINE)[0]
    parts = re.split(r"^==== Source: (.+?) ====\s*$", body, flags=re.MULTILINE)
    if len(parts) == 1:
        return {"main.sol": body}
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts), 2)}


def compile_asts(solc: str, sources: dict[str, str]) -> dict[str, dict]:
    """The compact AST of each source, with solc's standard JSON interface"""
    standard_json = {
        "language": "Solidity",
        "sources": {path: {"content": content} for path, content in sources.items()},
        "settings": {"outputSelection": {"*": {"": ["ast"]}}},
    }
    completed = subprocess.run(
        [solc, "--standard-json"],
        input=json.dumps(standard_json),
        capture_output=True,
        text=True,
        check=True,
    )
    output = json.loads(completed.stdout)
    errors = [e["formattedMessage"] for e in output.get("errors", []) if e["severity"] == "error"]
    assert not errors, "\n".join(errors)
    return {path: source["ast"] for path, source in output["sources"].items()}


def _convert(raw_asts: dict[str, dict]) -> dict[str, n.SourceUnit]:
    """The typed ASTs, keyed by the path imports use"""
    units = {}
    for path, raw in raw_asts.items():
        unit = convert_source_unit(raw)
        units[unit.absolute_path or path] = unit
    return units


def _graph(units: dict[str, n.SourceUnit]) -> ScopeGraph:
    graph = ScopeGraph()
    for path, unit in units.items():
        graph.add_source_unit(path, unit)
    return graph


def _references(units: dict[str, n.SourceUnit]) -> list[Reference]:
    found = []
    for unit in units.values():
        for node in walk(unit):
            if isinstance(node, (n.Identifier, n.IdentifierPath, n.UserDefinedTypeName)):
                found.append(node)
            elif isinstance(node, n.MemberAccess):
                found.append(node)
    return found


def _verify(units: dict[str, n.SourceUnit], block_scoped: bool, exports: Exports) -> list[str]:
    graph = _graph(units)
    resolver = Resolver(graph, block_scoped, verify=True)
    problems = resolver.resolve(units) + resolver.mismatches
    for path, unit in units.items() if exports != "none" else []:
        expected = {(name, i) for name, ids in unit.exported_symbols.items() for i in ids}
        visible = {
            (name, declaration.id)
            for name in graph.top_level_names(path)
            for declaration in graph.lookup_top_level(path, name)
        }
        if expected != visible and (exports == "exact" or not expected <= visible):
            problems.append(
                f"{path}: solc exports {expected - visible} more, {visible - expected} less"
            )
    return problems


def _refill(raw_asts: dict[str, dict], block_scoped: bool) -> list[str]:
    """Remove the references solc found, and check that the resolver finds them again"""
    units = _convert(raw_asts)
    graph = _graph(units)
    expected: list[tuple[Reference, int | None]] = []
    for node in _references(units):
        if node.referenced_declaration is not None:
            expected.append((node, node.referenced_declaration))
            node.referenced_declaration = None
    Resolver(graph, block_scoped).resolve(units)
    problems = []
    for node, solc_reference in expected:
        if isinstance(node, n.MemberAccess) and not _is_module_member(node, graph):
            continue
        if solc_reference not in graph.declarations:
            # A builtin, or a member the resolver does not bind (struct fields, enum values...)
            solc_reference = None
        if node.referenced_declaration != solc_reference and not _same_overload_set(
            node, solc_reference, graph
        ):
            problems.append(
                f"{node.src}: solc binds {solc_reference}, the resolver {node.referenced_declaration}"
            )
    return problems


def _is_module_member(node: n.MemberAccess, graph: ScopeGraph) -> bool:
    base = node.expression
    if not isinstance(base, (n.Identifier, n.MemberAccess)):
        return False
    namespace = graph.declarations.get(base.referenced_declaration or -1)
    return namespace is not None and namespace.kind is DeclKind.MODULE


def _same_overload_set(node: Reference, solc_reference: int | None, graph: ScopeGraph) -> bool:
    """A path, as in "using {f} for T", names every overload of f; solc picks one of them"""
    if not isinstance(node, n.IdentifierPath) or solc_reference is None:
        return False
    chosen = graph.declarations.get(node.referenced_declaration or -1)
    expected = graph.declarations[solc_reference]
    return chosen is not None and chosen.name == expected.name and chosen.unit == expected.unit


def check_against_solc(
    raw_asts: dict[str, dict], block_scoped: bool = True, exports: Exports = "exact"
) -> list[str]:
    """
    Problems found comparing the resolver with solc. exports is "none" for ASTs without
    exportedSymbols (solc < 0.4.12 legacy ASTs), "subset" for solc < 0.8.8 whose exportedSymbols
    miss the symbols imported with an alias (ethereum/solidity#11881).
    """
    units = _convert(raw_asts)
    return _verify(units, block_scoped, exports) + _refill(raw_asts, block_scoped)
