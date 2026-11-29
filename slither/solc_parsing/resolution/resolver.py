"""
Resolution pass: binds every name of the typed AST to the declaration it denotes.

The pass runs once all the source units of a compilation unit are converted, before any
declaration is analyzed. It walks the AST with the scope graph of
slither.solc_parsing.resolution.scope_graph and, for every Identifier, IdentifierPath,
UserDefinedTypeName and MemberAccess on an imported module:

- keeps solc's referencedDeclaration when solc reported one, and checks that it denotes a
  declaration of the graph (or a builtin);
- otherwise (legacy AST of solc < 0.4.12, which reports no reference) sets it to the declaration
  the name lookup finds.

After the pass, the rest of the parsing binds names through their referenced_declaration only.
Builtins (msg, this, keccak256, ...) have no declaration: their reference is left unset, or is an
id solc reserves for them, and they are bound by name.

Local variables are scoped as in solc: by function before 0.5.0, by block since.

With verify=True, the pass also looks up the names solc resolved and records every disagreement
in mismatches; the resolution tests use solc as the oracle of the lookup this way.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator

from slither.core.declarations.solidity_variables import SOLIDITY_FUNCTIONS, SOLIDITY_VARIABLES
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.resolution.scope_graph import (
    Declaration,
    DeclKind,
    Scope,
    ScopeGraph,
    ScopeKind,
    src_end,
    src_offset,
)

BUILTIN_NAMES = frozenset(
    {name.split("(")[0].strip() for name in SOLIDITY_FUNCTIONS}
    | set(SOLIDITY_VARIABLES)
    | {"type", "sha3", "suicide", "log0", "log1", "log2", "log3", "log4"}
)

_FIELDS: dict[type, tuple[str, ...]] = {}

_LOCATIONS = re.compile(r" (memory|storage|calldata|pointer|ref|slice)\b")


def _children(node: object) -> Iterator[object]:
    """The dataclass instances directly held by node."""
    names = _FIELDS.get(type(node))
    if names is None:
        if not dataclasses.is_dataclass(node) or isinstance(node, type):
            return
        names = tuple(f.name for f in dataclasses.fields(node))
        _FIELDS[type(node)] = names
    for name in names:
        value = getattr(node, name)
        if isinstance(value, list):
            yield from (v for v in value if dataclasses.is_dataclass(v))
        elif dataclasses.is_dataclass(value):
            yield value


def walk(node: object) -> Iterator[object]:
    """node and the AST nodes it holds, in depth first order"""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(_children(current))


def _parameter_types(type_string: str | None) -> str | None:
    """The parameter types of a function type string, as in "uint256,bool" """
    if type_string is None or not type_string.startswith("function "):
        return None
    start = type_string.find("(")
    depth = 0
    for index in range(start, len(type_string)):
        depth += {"(": 1, ")": -1}.get(type_string[index], 0)
        if depth == 0:
            return _LOCATIONS.sub("", type_string[start + 1 : index]).replace(" ", "")
    return None


def _declared_parameter_types(declaration: Declaration) -> str | None:
    node = declaration.node
    if not isinstance(node, (n.FunctionDefinition, n.EventDefinition, n.ErrorDefinition)):
        return None
    types = [p.type_string or "" for p in node.parameters.parameters]
    return _LOCATIONS.sub("", ",".join(types)).replace(" ", "")


def select(candidates: list[Declaration], type_string: str | None) -> Declaration:
    """The candidate an overloaded name denotes, from the type solc gave to the reference."""
    if len(candidates) > 1:
        wanted = _parameter_types(type_string)
        for candidate in candidates:
            if wanted is not None and _declared_parameter_types(candidate) == wanted:
                return candidate
    return candidates[0]


class Resolver:
    def __init__(self, graph: ScopeGraph, block_scoped: bool, verify: bool = False) -> None:
        self._graph = graph
        self._block_scoped = block_scoped
        self._verify = verify
        # (referenced declaration, name, location) of the references solc resolved
        self._solc_references: list[tuple[int, str, str]] = []
        self.mismatches: list[str] = []

    def resolve(self, units: dict[str, n.SourceUnit]) -> list[str]:
        """Resolve units, return the references to unknown declarations."""
        for path, unit in units.items():
            scope = self._graph.units[path]
            for part in unit.nodes:
                self._visit_top_level(part, scope)
        return [
            f"{name} at {src} refers to the unknown declaration {ref}"
            for ref, name, src in self._solc_references
            if ref not in self._graph.declarations and ref >= 0 and name not in BUILTIN_NAMES
        ]

    # region Declarations

    def _visit_top_level(self, part: n.SourceUnitPart, scope: Scope) -> None:
        if isinstance(part, n.ContractDefinition):
            self._visit_contract(part, scope)
        elif isinstance(part, (n.FunctionDefinition, n.ModifierDefinition)):
            self._visit_function(part, scope)
        elif not isinstance(part, (n.ImportDirective, n.PragmaDirective)):
            self._visit(part, scope)

    def _visit_contract(self, contract: n.ContractDefinition, unit_scope: Scope) -> None:
        assert contract.id is not None
        scope = self._graph.contract_scopes[contract.id]
        for base in contract.base_contracts:
            self._visit(base.base_name, unit_scope)
            for argument in base.arguments or []:
                self._visit(argument, scope)
        if contract.storage_layout_base_slot is not None:
            self._visit(contract.storage_layout_base_slot, scope)
        for part in contract.nodes:
            if isinstance(part, (n.FunctionDefinition, n.ModifierDefinition)):
                self._visit_function(part, scope)
            else:
                self._visit(part, scope)

    def _visit_function(
        self, function: n.FunctionDefinition | n.ModifierDefinition, parent: Scope
    ) -> None:
        scope = Scope(ScopeKind.FUNCTION, parent, parent.unit)
        parameters = list(function.parameters.parameters)
        if isinstance(function, n.FunctionDefinition):
            parameters += function.return_parameters.parameters
        for parameter in parameters:
            self._declare_local(parameter, scope, 0)
            self._visit(parameter, scope)
        # Modifier arguments can use the parameters, as in "f(uint a) m(a)"
        for modifier in function.modifiers if isinstance(function, n.FunctionDefinition) else []:
            self._visit(modifier, scope)
        for override in function.overrides:
            self._visit(override, parent)
        if function.body is None:
            return
        if not self._block_scoped:
            for local in _locals_of(function.body):
                self._declare_local(local, scope, 0)
        self._visit(function.body, scope)

    def _declare_local(self, variable: n.VariableDeclaration, scope: Scope, at: int) -> None:
        if variable.id is None or variable.name == "":
            return
        if variable.id in self._graph.declarations:
            # Declared with the function scope of a solc < 0.5 function
            return
        declaration = Declaration(
            variable.id, variable.name, DeclKind.LOCAL_VARIABLE, variable, scope.unit, at
        )
        self._graph.add_declaration(declaration, scope)

    # endregion
    # region Statements and expressions

    def _visit(self, node: object, scope: Scope) -> None:
        match node:
            case n.Identifier():
                self._resolve_identifier(node, scope)
            case n.IdentifierPath() | n.UserDefinedTypeName():
                self._resolve_path(node, scope)
            case n.MemberAccess():
                self._visit(node.expression, scope)
                self._resolve_member(node)
            case n.Block() | n.UncheckedBlock() | n.ForStatement():
                self._visit_children(node, self._block(scope))
            case n.TryCatchClause():
                self._visit_clause(node, scope)
            case n.VariableDeclarationStatement():
                self._visit_declaration_statement(node, scope)
            case n.InlineAssembly():
                return
            case _:
                self._visit_children(node, scope)

    def _visit_children(self, node: object, scope: Scope) -> None:
        for child in _children(node):
            self._visit(child, scope)

    def _block(self, scope: Scope) -> Scope:
        if not self._block_scoped:
            return scope
        return Scope(ScopeKind.BLOCK, scope, scope.unit)

    def _visit_clause(self, clause: n.TryCatchClause, scope: Scope) -> None:
        clause_scope = self._block(scope)
        for parameter in clause.parameters.parameters if clause.parameters else []:
            self._declare_local(parameter, clause_scope, 0)
            self._visit(parameter, clause_scope)
        self._visit(clause.block, clause_scope)

    def _visit_declaration_statement(
        self, statement: n.VariableDeclarationStatement, scope: Scope
    ) -> None:
        # A local variable is visible after its declaration statement, as in "uint x = x;"
        visible_from = src_end(statement.src)
        for variable in statement.declarations:
            if variable is not None:
                self._declare_local(variable, scope, visible_from)
        self._visit_children(statement, scope)

    # endregion
    # region References

    def _resolve_identifier(self, node: n.Identifier, scope: Scope) -> None:
        at = src_offset(node.src)
        if node.referenced_declaration is not None:
            self._check(node.referenced_declaration, node.name, node.src)
            if self._verify:
                found = self._graph.lookup(scope, node.name, at)
                builtin = node.name in BUILTIN_NAMES
                self._compare(
                    node.referenced_declaration, found, node.type_string, node.src, builtin
                )
            return
        found = self._graph.lookup(scope, node.name, at)
        if found:
            node.referenced_declaration = select(found, node.type_string).id

    def _resolve_path(self, node: n.IdentifierPath | n.UserDefinedTypeName, scope: Scope) -> None:
        if node.name is None:
            return
        if node.referenced_declaration is not None:
            self._check(node.referenced_declaration, node.name, node.src)
            if self._verify:
                found = self._graph.lookup_path(scope, node.name, src_offset(node.src))
                self._compare(node.referenced_declaration, found, None, node.src, is_path=True)
            return
        found = self._graph.lookup_path(scope, node.name, src_offset(node.src))
        if found:
            node.referenced_declaration = found[0].id

    def _resolve_member(self, node: n.MemberAccess) -> None:
        base = node.expression
        if not isinstance(base, (n.Identifier, n.MemberAccess)):
            return
        namespace = self._graph.declarations.get(base.referenced_declaration or -1)
        if namespace is None or namespace.kind not in (DeclKind.MODULE, DeclKind.CONTRACT):
            return
        found = self._graph.lookup_in_namespace(namespace, node.member_name)
        if node.referenced_declaration is None:
            if found and namespace.kind is DeclKind.MODULE:
                node.referenced_declaration = select(found, node.type_string).id
            return
        if self._verify and (found or namespace.kind is DeclKind.MODULE):
            self._compare(node.referenced_declaration, found, node.type_string, node.src)

    def _check(self, referenced_declaration: int, name: str, src: str) -> None:
        self._solc_references.append((referenced_declaration, name, src))

    def _compare(
        self,
        expected: int,
        found: list[Declaration],
        type_string: str | None,
        src: str,
        builtin: bool = False,
        is_path: bool = False,
    ) -> None:
        if expected < 0 or (builtin and not found):
            return
        ids = [d.id for d in found]
        # A path (as in "using {f} for T") can name an overload set, a reference names one function
        chosen = (
            expected in ids
            if is_path
            else bool(found) and select(found, type_string).id == expected
        )
        if not chosen:
            self.mismatches.append(f"{src}: solc binds {expected}, the scope graph finds {ids}")

    # endregion


def _locals_of(body: n.Block) -> Iterator[n.VariableDeclaration]:
    """The local variables declared in body, which solc < 0.5 scopes by function."""
    for node in walk(body):
        if isinstance(node, n.VariableDeclarationStatement):
            yield from (d for d in node.declarations if d is not None)
        elif isinstance(node, n.TryCatchClause) and node.parameters is not None:
            yield from node.parameters.parameters
