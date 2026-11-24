"""Recognize relative updates of a storage slot inside one node.

x += a, x = x + a and x = x - a read x only to update it. Telling these
reads and writes apart from plain ones lets the reentrancy analysis see that
two increments of the same balance commute.
"""

from dataclasses import dataclass, field

from slither.analyses.reentrancy.state import AccessKind
from slither.core.cfg.node import Node
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Assignment, Binary, BinaryType, Index, Member, Operation
from slither.slithir.variables.constant import Constant

SyntacticKey = tuple[object, ...]


@dataclass
class RelativeUpdates:
    # (id(operation), id(variable)) of reads consumed by a relative update
    update_reads: set[tuple[int, int]] = field(default_factory=set)
    writes: dict[Operation, AccessKind] = field(default_factory=dict)


def _operand_key(variable: object) -> SyntacticKey:
    if isinstance(variable, Constant):
        return ("const", str(variable.value))
    return ("var", str(variable))


def _key(variable: object, keys: dict[int, SyntacticKey]) -> SyntacticKey | None:
    if id(variable) in keys:
        return keys[id(variable)]
    if isinstance(variable, StateVariable):
        return ("state", variable.canonical_name)
    if isinstance(variable, LocalVariable) and variable.is_storage:
        return ("local", id(variable))
    return None


def _reference_keys(node: Node) -> dict[int, SyntacticKey]:
    keys: dict[int, SyntacticKey] = {}
    for ir in node.irs:
        if isinstance(ir, Index):
            base = _key(ir.variable_left, keys)
            if base is not None:
                keys[id(ir.lvalue)] = ("index", base, _operand_key(ir.variable_right))
        elif isinstance(ir, Member):
            base = _key(ir.variable_left, keys)
            if base is not None:
                keys[id(ir.lvalue)] = ("member", base, str(ir.variable_right))
    return keys


def _relative_operand(ir: Binary, keys: dict[int, SyntacticKey]) -> object | None:
    if _key(ir.variable_left, keys) is not None:
        return ir.variable_left
    if ir.type is BinaryType.ADDITION and _key(ir.variable_right, keys) is not None:
        return ir.variable_right
    return None


def relative_kind(ir: Binary) -> AccessKind | None:
    """Kind of write done by x = x + a or x = x - a, None for other operators."""
    if ir.type is BinaryType.ADDITION:
        return AccessKind.WRITE_INCREMENT
    if ir.type is not BinaryType.SUBTRACTION:
        return None
    if ir.node.scope.is_checked:
        return AccessKind.WRITE_DECREMENT_CHECKED
    return AccessKind.WRITE_DECREMENT


def relative_updates(node: Node) -> RelativeUpdates:
    keys = _reference_keys(node)
    result = RelativeUpdates()
    candidates: dict[int, tuple[Binary, object, AccessKind]] = {}
    for ir in node.irs:
        if isinstance(ir, Binary) and ir.type in (BinaryType.ADDITION, BinaryType.SUBTRACTION):
            operand = _relative_operand(ir, keys)
            kind = relative_kind(ir)
            if operand is not None and kind is not None and _key(ir.lvalue, keys) is None:
                candidates[id(ir.lvalue)] = (ir, operand, kind)
        elif isinstance(ir, Assignment) and id(ir.rvalue) in candidates:
            binary, operand, kind = candidates[id(ir.rvalue)]
            target = _key(ir.lvalue, keys)
            if target is not None and target == _key(operand, keys):
                result.update_reads.add((id(binary), id(operand)))
                result.writes[ir] = kind
    return result
