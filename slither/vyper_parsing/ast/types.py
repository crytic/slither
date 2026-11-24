"""
Typed view of the Vyper (>= 0.4) annotated AST.

Every node keeps the type that the Vyper compiler inferred for it (``vy_type``), so the
frontend does not have to guess types during lowering.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

JsonDict = dict[str, Any]


@dataclass(frozen=True, slots=True, kw_only=True)
class DeclRef:
    """Reference to a declaration node: the source unit it is in and its node id."""

    source_id: int
    node_id: int


@dataclass(frozen=True, slots=True, kw_only=True)
class VyType:
    """Type annotation attached by the Vyper compiler to an expression or declaration."""

    name: str
    typeclass: str
    data: JsonDict = field(compare=False, hash=False, repr=False)
    # True when the node denotes the type itself (``IERC20`` in ``IERC20(addr)``)
    is_type_ref: bool = False

    @property
    def decl(self) -> DeclRef | None:
        node = self.data.get("type_decl_node")
        if not isinstance(node, dict):
            return None
        return DeclRef(source_id=int(node["source_id"]), node_id=int(node["node_id"]))

    def member(self, key: str) -> VyType | None:
        """Return a nested type such as ``value_type`` or ``key_type``."""
        raw = self.data.get(key)
        if not isinstance(raw, dict):
            return None
        return vy_type_from_json(raw)

    @property
    def length(self) -> int | None:
        raw = self.data.get("length")
        return raw if isinstance(raw, int) else None


def vy_type_from_json(raw: JsonDict) -> VyType:
    type_t = raw.get("type_t")
    if isinstance(type_t, dict):
        inner = vy_type_from_json(type_t)
        return VyType(name=inner.name, typeclass=inner.typeclass, data=inner.data, is_type_ref=True)
    return VyType(
        name=str(raw.get("name", "")),
        typeclass=str(raw.get("typeclass", "")),
        data=raw,
    )


@dataclass(slots=True, kw_only=True)
class ASTNode:
    src: str
    node_id: int
    vy_type: VyType | None = None


# region Top level


@dataclass(slots=True, kw_only=True)
class Module(ASTNode):
    name: str
    path: str
    resolved_path: str
    source_id: int
    is_interface: bool
    nonreentrancy_by_default: bool
    doc_string: str | None
    body: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class ImportDecl(ASTNode):
    """``import x as y`` or ``from a import x as y``, after the compiler resolved it."""

    alias: str
    qualified_name: str
    import_source_id: int | None
    resolved_path: str | None


@dataclass(slots=True, kw_only=True)
class ModuleDirective(ASTNode):
    """``implements:``, ``initializes:``, ``uses:`` and ``exports:`` declarations."""

    kind: str
    annotation: ASTNode


@dataclass(slots=True, kw_only=True)
class EventDef(ASTNode):
    name: str
    doc_string: str | None
    body: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class ErrorDef(ASTNode):
    """Custom error (Vyper >= 0.5)."""

    name: str
    doc_string: str | None
    body: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class StructDef(ASTNode):
    name: str
    doc_string: str | None
    body: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class FlagDef(ASTNode):
    name: str
    doc_string: str | None
    members: list[str]


@dataclass(slots=True, kw_only=True)
class InterfaceDef(ASTNode):
    name: str
    doc_string: str | None
    body: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class VariableDecl(ASTNode):
    target: Name
    annotation: ASTNode
    value: ASTNode | None
    is_constant: bool
    is_immutable: bool
    is_public: bool
    is_transient: bool
    is_reentrant: bool


@dataclass(slots=True, kw_only=True)
class Arg(ASTNode):
    arg: str
    annotation: ASTNode


@dataclass(slots=True, kw_only=True)
class Arguments(ASTNode):
    args: list[Arg]
    defaults: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class FunctionDef(ASTNode):
    name: str
    doc_string: str | None
    args: Arguments
    returns: ASTNode | None
    decorators: list[ASTNode]
    body: list[ASTNode]


# endregion
# region Statements


@dataclass(slots=True, kw_only=True)
class AnnAssign(ASTNode):
    target: Name
    annotation: ASTNode
    value: ASTNode | None


@dataclass(slots=True, kw_only=True)
class Assign(ASTNode):
    target: ASTNode
    value: ASTNode


@dataclass(slots=True, kw_only=True)
class AugAssign(ASTNode):
    target: ASTNode
    op: str
    value: ASTNode


@dataclass(slots=True, kw_only=True)
class Expr(ASTNode):
    value: ASTNode


@dataclass(slots=True, kw_only=True)
class Log(ASTNode):
    value: ASTNode


@dataclass(slots=True, kw_only=True)
class Return(ASTNode):
    value: ASTNode | None


@dataclass(slots=True, kw_only=True)
class If(ASTNode):
    test: ASTNode
    body: list[ASTNode]
    orelse: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class For(ASTNode):
    target: AnnAssign
    iter: ASTNode
    body: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class Break(ASTNode):
    pass


@dataclass(slots=True, kw_only=True)
class Continue(ASTNode):
    pass


@dataclass(slots=True, kw_only=True)
class Pass(ASTNode):
    pass


@dataclass(slots=True, kw_only=True)
class Assert(ASTNode):
    test: ASTNode
    msg: ASTNode | None


@dataclass(slots=True, kw_only=True)
class Raise(ASTNode):
    exc: ASTNode | None


# endregion
# region Expressions


@dataclass(slots=True, kw_only=True)
class Name(ASTNode):
    id: str
    # Declaration of the variable the name refers to (local, argument or module variable)
    decl: DeclRef | None = None


@dataclass(slots=True, kw_only=True)
class Attribute(ASTNode):
    value: ASTNode
    attr: str
    # Declaration of the module variable accessed (``self.x``, ``lib.x``)
    decl: DeclRef | None = None


@dataclass(slots=True, kw_only=True)
class Keyword(ASTNode):
    arg: str
    value: ASTNode


@dataclass(slots=True, kw_only=True)
class Call(ASTNode):
    func: ASTNode
    args: list[ASTNode]
    keywords: list[Keyword]

    def keyword(self, name: str) -> ASTNode | None:
        return next((k.value for k in self.keywords if k.arg == name), None)


@dataclass(slots=True, kw_only=True)
class ExtCall(ASTNode):
    """``extcall`` (state changing) or ``staticcall`` (read only) external call."""

    call: Call
    is_static: bool


@dataclass(slots=True, kw_only=True)
class Subscript(ASTNode):
    value: ASTNode
    slice: ASTNode


@dataclass(slots=True, kw_only=True)
class Tuple(ASTNode):
    elements: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class VyList(ASTNode):
    elements: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class BinOp(ASTNode):
    left: ASTNode
    op: str
    right: ASTNode


@dataclass(slots=True, kw_only=True)
class Compare(ASTNode):
    left: ASTNode
    op: str
    right: ASTNode


@dataclass(slots=True, kw_only=True)
class BoolOp(ASTNode):
    op: str
    values: list[ASTNode]


@dataclass(slots=True, kw_only=True)
class UnaryOp(ASTNode):
    op: str
    operand: ASTNode


@dataclass(slots=True, kw_only=True)
class IfExp(ASTNode):
    test: ASTNode
    body: ASTNode
    orelse: ASTNode


@dataclass(slots=True, kw_only=True)
class Int(ASTNode):
    value: int


@dataclass(slots=True, kw_only=True)
class Decimal(ASTNode):
    value: str


@dataclass(slots=True, kw_only=True)
class Hex(ASTNode):
    value: str


@dataclass(slots=True, kw_only=True)
class Str(ASTNode):
    value: str


@dataclass(slots=True, kw_only=True)
class Bytes(ASTNode):
    """``b"..."`` and ``x"..."`` literals; ``value`` is the 0x-prefixed hex encoding."""

    value: str


@dataclass(slots=True, kw_only=True)
class NameConstant(ASTNode):
    value: bool


@dataclass(slots=True, kw_only=True)
class NamedExpr(ASTNode):
    """``dep := dep`` in ``initializes: lib[dep := dep]``."""

    target: ASTNode
    value: ASTNode


@dataclass(slots=True, kw_only=True)
class EllipsisNode(ASTNode):
    pass


# endregion
