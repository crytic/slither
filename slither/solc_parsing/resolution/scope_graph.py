"""
Scope graph of the Solidity source units of a compilation unit.

Name resolution follows the scope graph model of Néron et al. ("A Theory of Name Resolution",
ESOP 2015), restricted to what Solidity needs:

- A source unit scope holds the unit's own top level declarations. Its import edges bring in
  names from other units: "import 'f'" (and "import * from"): every name visible at the top
  level of f, so plain imports are transitive and may be cyclic; "import 'f' as M" (and
  "import * as M from 'f'"): a module declaration M whose members are the names visible at the
  top level of f; "import {a as b} from 'f'": b denotes what a denotes at the top level of f.
- A contract scope holds the contract's members. Its inheritance edges follow solc's C3
  linearization: members of the bases are visible unless private. The linearization lists the
  most derived contract first, so an overriding function comes before the functions it
  overrides.
- Function, modifier and block scopes hold parameters and local variables. They are built by the
  resolver while it walks the bodies, see slither.solc_parsing.resolution.resolver.

Declarations are keyed by their solc AST id. A lookup walks the lexical parents of a scope,
from the innermost one, and stops at the first scope where the name is visible.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.exceptions import ParsingError


class DeclKind(enum.Enum):
    CONTRACT = enum.auto()
    FUNCTION = enum.auto()
    MODIFIER = enum.auto()
    STATE_VARIABLE = enum.auto()
    LOCAL_VARIABLE = enum.auto()
    TOP_LEVEL_VARIABLE = enum.auto()
    STRUCT = enum.auto()
    ENUM = enum.auto()
    EVENT = enum.auto()
    ERROR = enum.auto()
    TYPE_ALIAS = enum.auto()
    MODULE = enum.auto()


class ScopeKind(enum.Enum):
    SOURCE_UNIT = enum.auto()
    CONTRACT = enum.auto()
    FUNCTION = enum.auto()
    BLOCK = enum.auto()


# Kinds that several declarations can share a name of, in a single scope
OVERLOADABLE = frozenset({DeclKind.FUNCTION, DeclKind.EVENT})


@dataclass(eq=False, slots=True)
class Declaration:
    id: int
    name: str
    kind: DeclKind
    node: n.ASTNode
    # Source unit the declaration is in
    unit: str
    # Offset from which a block scoped local variable is visible
    visible_from: int = 0
    # Import directive of a module declaration (import "f" as M)
    module_target: str | None = None

    @property
    def is_private(self) -> bool:
        node = self.node
        if isinstance(node, (n.FunctionDefinition, n.VariableDeclaration)):
            return node.visibility == "private"
        return False


@dataclass(eq=False, slots=True)
class Scope:
    kind: ScopeKind
    parent: Scope | None
    unit: str
    names: dict[str, list[Declaration]] = field(default_factory=dict)
    # Set for a contract scope
    contract: n.ContractDefinition | None = None

    def declare(self, declaration: Declaration) -> None:
        self.names.setdefault(declaration.name, []).append(declaration)


@dataclass(slots=True)
class ImportEdge:
    target: str
    # Set for "import 'f' as M"
    module: Declaration | None
    # (foreign, local) names of "import {foreign as local} from 'f'"
    symbols: list[tuple[str, str]]


def src_offset(src: str) -> int:
    return int(src.split(":", 1)[0])


def src_end(src: str) -> int:
    start, length, _ = src.split(":", 2)
    return int(start) + int(length)


class ScopeGraph:
    """Source unit and contract scopes, with the import and inheritance edges between them."""

    def __init__(self) -> None:
        self.declarations: dict[int, Declaration] = {}
        self.units: dict[str, Scope] = {}
        self.contract_scopes: dict[int, Scope] = {}
        self.imports: dict[str, list[ImportEdge]] = {}
        # Memoized "import 'f'" closures and top level lookups
        self._plain_closure: dict[str, list[str]] = {}
        self._exported: dict[tuple[str, str], list[Declaration]] = {}

    # region Building

    def add_declaration(self, declaration: Declaration, scope: Scope) -> None:
        previous = self.declarations.get(declaration.id)
        if previous is not None and previous is not declaration:
            raise ParsingError(
                f"Two declarations have the AST id {declaration.id}: {previous.name} in "
                f"{previous.unit} and {declaration.name} in {declaration.unit}. The source units "
                "were not compiled together; analyze them as one compilation unit."
            )
        self.declarations[declaration.id] = declaration
        scope.declare(declaration)

    def add_source_unit(self, path: str, unit: n.SourceUnit) -> None:
        scope = Scope(ScopeKind.SOURCE_UNIT, None, path)
        self.units[path] = scope
        self.imports[path] = []
        for part in unit.nodes:
            self._add_top_level(part, scope)

    def _add_top_level(self, part: n.SourceUnitPart, scope: Scope) -> None:
        if isinstance(part, n.ImportDirective):
            self._add_import(part, scope)
        elif isinstance(part, n.ContractDefinition):
            self._add_contract(part, scope)
        elif not isinstance(part, (n.PragmaDirective, n.UsingForDirective)):
            kind = _member_kind(part, top_level=True)
            self._declare(part, part.name, kind, scope)

    def _declare(self, node: n.ASTNode, name: str, kind: DeclKind, scope: Scope) -> None:
        if node.id is None:
            return
        self.add_declaration(Declaration(node.id, name, kind, node, scope.unit), scope)

    def _add_import(self, directive: n.ImportDirective, scope: Scope) -> None:
        module = None
        if directive.unit_alias is not None and directive.id is not None:
            module = Declaration(
                directive.id,
                directive.unit_alias,
                DeclKind.MODULE,
                directive,
                scope.unit,
                module_target=directive.absolute_path,
            )
            self.add_declaration(module, scope)
        symbols = [
            (alias.foreign, alias.local or alias.foreign)
            for alias in directive.symbol_aliases
            if alias.foreign is not None
        ]
        self.imports[scope.unit].append(ImportEdge(directive.absolute_path, module, symbols))

    def _add_contract(self, contract: n.ContractDefinition, unit_scope: Scope) -> None:
        self._declare(contract, contract.name, DeclKind.CONTRACT, unit_scope)
        scope = Scope(ScopeKind.CONTRACT, unit_scope, unit_scope.unit, contract=contract)
        if contract.id is not None:
            self.contract_scopes[contract.id] = scope
        for part in contract.nodes:
            if isinstance(part, n.UsingForDirective) or _is_constructor_like(part, contract):
                continue
            self._declare(part, part.name, _member_kind(part, top_level=False), scope)

    # endregion
    # region Lookup

    def lookup(self, scope: Scope, name: str, at: int) -> list[Declaration]:
        """The declarations name denotes at offset at of scope, innermost scope first."""
        current: Scope | None = scope
        while current is not None:
            found = self.lookup_local(current, name, at)
            if found:
                return found
            current = current.parent
        return []

    def lookup_local(self, scope: Scope, name: str, at: int) -> list[Declaration]:
        """The declarations named name in scope itself, without its lexical parents."""
        if scope.kind is ScopeKind.SOURCE_UNIT:
            return self.lookup_top_level(scope.unit, name)
        if scope.kind is ScopeKind.CONTRACT:
            assert scope.contract is not None
            return self.lookup_member(scope.contract, name)
        return [d for d in scope.names.get(name, []) if d.visible_from <= at]

    def lookup_member(self, contract: n.ContractDefinition, name: str) -> list[Declaration]:
        """Members named name of a contract, most derived first, following its linearization."""
        found: list[Declaration] = []
        for base_id in contract.linearized_base_contracts:
            base_scope = self.contract_scopes.get(base_id)
            if base_scope is None:
                continue
            inherited = base_scope.contract is not contract
            for declaration in base_scope.names.get(name, []):
                if inherited and declaration.is_private:
                    continue
                if declaration.kind not in OVERLOADABLE:
                    # The most derived declaration hides the ones of the bases
                    return found or [declaration]
                found.append(declaration)
        return found

    def lookup_top_level(self, unit: str, name: str) -> list[Declaration]:
        """The declarations name denotes at the top level of unit, imported ones included."""
        key = (unit, name)
        cached = self._exported.get(key)
        if cached is not None:
            return cached
        # Breaks cycles of symbol aliases, which solc rejects
        self._exported[key] = []
        found: list[Declaration] = []
        for reachable in self.plain_import_closure(unit):
            found += self._lookup_unit_local(reachable, name)
        result = _unique(found)
        self._exported[key] = result
        return result

    def _lookup_unit_local(self, unit: str, name: str) -> list[Declaration]:
        scope = self.units.get(unit)
        if scope is None:
            return []
        found = list(scope.names.get(name, []))
        for edge in self.imports[unit]:
            for foreign, local in edge.symbols:
                if local == name:
                    found += self.lookup_top_level(edge.target, foreign)
        return found

    def plain_import_closure(self, unit: str) -> list[str]:
        """unit and the units it reaches through "import 'f'" edges, in breadth first order."""
        cached = self._plain_closure.get(unit)
        if cached is not None:
            return cached
        closure = [unit]
        seen = {unit}
        for current in closure:
            for edge in self.imports.get(current, []):
                if edge.module is None and not edge.symbols and edge.target not in seen:
                    seen.add(edge.target)
                    closure.append(edge.target)
        self._plain_closure[unit] = closure
        return closure

    def top_level_names(self, unit: str) -> set[str]:
        """Every name visible at the top level of unit."""
        names: set[str] = set()
        for reachable in self.plain_import_closure(unit):
            scope = self.units.get(reachable)
            if scope is None:
                continue
            names.update(scope.names)
            for edge in self.imports[reachable]:
                names.update(local for _, local in edge.symbols)
        return names

    def lookup_path(self, scope: Scope, path: str, at: int) -> list[Declaration]:
        """The declarations a possibly qualified name, as in "M.C.S", denotes."""
        first, *members = path.split(".")
        found = self.lookup(scope, first, at)
        for member in members:
            if len(found) != 1:
                return []
            found = self.lookup_in_namespace(found[0], member)
        return found

    def lookup_in_namespace(self, namespace: Declaration, name: str) -> list[Declaration]:
        """Members named name of a module or contract declaration."""
        if namespace.kind is DeclKind.MODULE:
            assert namespace.module_target is not None
            return self.lookup_top_level(namespace.module_target, name)
        if namespace.kind is DeclKind.CONTRACT:
            assert isinstance(namespace.node, n.ContractDefinition)
            return self.lookup_member(namespace.node, name)
        return []

    # endregion


def _member_kind(part: n.ContractPart | n.SourceUnitPart, top_level: bool) -> DeclKind:
    if isinstance(part, n.VariableDeclaration):
        return DeclKind.TOP_LEVEL_VARIABLE if top_level else DeclKind.STATE_VARIABLE
    kind = _KINDS.get(type(part))
    if kind is None:
        raise ParsingError(f"Unexpected declaration {type(part).__name__} at {part.src}")
    return kind


_KINDS: dict[type, DeclKind] = {
    n.FunctionDefinition: DeclKind.FUNCTION,
    n.ModifierDefinition: DeclKind.MODIFIER,
    n.EventDefinition: DeclKind.EVENT,
    n.ErrorDefinition: DeclKind.ERROR,
    n.StructDefinition: DeclKind.STRUCT,
    n.EnumDefinition: DeclKind.ENUM,
    n.UserDefinedValueTypeDefinition: DeclKind.TYPE_ALIAS,
}


def _is_constructor_like(part: n.ContractPart, contract: n.ContractDefinition) -> bool:
    """
    Constructors, fallback and receive functions, which no name denotes. Before solc 0.4.22 a
    constructor is the function named after its contract, which old ASTs do not mark.
    """
    if not isinstance(part, n.FunctionDefinition):
        return False
    return part.kind != "function" or part.name == contract.name


def _unique(found: list[Declaration]) -> list[Declaration]:
    """found without repetitions, as a declaration can be reached through several imports."""
    seen: set[int] = set()
    unique = []
    for declaration in found:
        if declaration.id not in seen:
            seen.add(declaration.id)
            unique.append(declaration)
    return unique
