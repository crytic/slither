"""Recognize relative updates of a storage slot inside one node.

x += a, x = x + a and x = x - a read x only to update it, and so do x = x.add(a) and
x = add(x, a) with SafeMath-style helpers (pure functions returning the sum or the
difference of their two parameters). Telling these reads and writes apart from plain
ones lets the reentrancy analysis see that two increments of the same balance commute.
"""

from weakref import WeakKeyDictionary

from dataclasses import dataclass, field

from slither.analyses.reentrancy.state import AccessKind
from slither.core.cfg.node import Node
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.declarations.binding import inline_callee
from slither.core.declarations.function import Function
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Index,
    InternalCall,
    LibraryCall,
    Member,
    Operation,
    Return,
)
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


_helpers: "WeakKeyDictionary[Function, BinaryType | None]" = WeakKeyDictionary()


def arithmetic_helper(function: Function) -> BinaryType | None:
    """ADDITION or SUBTRACTION if function touches no state and returns that operation of
    its two parameters, in this order (SafeMath's add and sub, which revert on overflow)."""
    if function not in _helpers:
        _helpers[function] = _arithmetic_helper(function)
    return _helpers[function]


def _arithmetic_helper(function: Function) -> BinaryType | None:
    parameters = function.parameters
    touches_state = (
        function.state_variables_read
        or function.state_variables_written
        or any(call.is_high_level for call in function.calls)
        or function.low_level_calls
    )
    if touches_state or len(parameters) != 2:
        return None
    operations: set[BinaryType] = set()
    binaries = {id(ir.lvalue): ir for node in function.nodes for ir in node.irs_of(Binary)}
    for node in function.nodes:
        for ir in node.irs:
            if isinstance(ir, Assignment) and id(ir.rvalue) in binaries:
                binaries[id(ir.lvalue)] = binaries[id(ir.rvalue)]
            if not isinstance(ir, Return):
                continue
            if len(ir.values) != 1 or id(ir.values[0]) not in binaries:
                return None
            binary = binaries[id(ir.values[0])]
            if (binary.variable_left, binary.variable_right) != tuple(parameters):
                return None
            operations.add(binary.type)
    if len(operations) != 1:
        return None
    operation = operations.pop()
    return operation if operation in (BinaryType.ADDITION, BinaryType.SUBTRACTION) else None


def _helper_update(binding: Function, ir: Operation) -> tuple[object, object, AccessKind] | None:
    """(x, a, kind) of TMP = add(x, a) or x.add(a), a call of binding."""
    if not isinstance(ir, (InternalCall, LibraryCall)) or len(ir.arguments) != 2:
        return None
    function = inline_callee(binding, ir)
    if function is None:
        return None
    operation = arithmetic_helper(function)
    if operation is BinaryType.ADDITION:
        return ir.arguments[0], ir.arguments[1], AccessKind.WRITE_INCREMENT
    if operation is BinaryType.SUBTRACTION:
        return ir.arguments[0], ir.arguments[1], AccessKind.WRITE_DECREMENT_CHECKED
    return None


def _overflow_guards(node: Node, keys: dict[int, SyntacticKey], result: RelativeUpdates) -> None:
    """`require(x + a > x)` (or `x < x + a`) only checks that adding a to x does not
    overflow: its reads of x serve the update of x, like those of `x += a`."""
    sums = {
        id(ir.lvalue): ir
        for ir in node.irs
        if isinstance(ir, Binary) and ir.type is BinaryType.ADDITION
    }
    for ir in node.irs:
        if not isinstance(ir, Binary):
            continue
        if ir.type in (BinaryType.GREATER, BinaryType.GREATER_EQUAL):
            total, slot = ir.variable_left, ir.variable_right
        elif ir.type in (BinaryType.LESS, BinaryType.LESS_EQUAL):
            total, slot = ir.variable_right, ir.variable_left
        else:
            continue
        addition = sums.get(id(total))
        if addition is None or _key(slot, keys) is None:
            continue
        operands = (addition.variable_left, addition.variable_right)
        if any(_key(o, keys) == _key(slot, keys) for o in operands):
            result.update_reads.add((id(ir), id(slot)))
            for operand in operands:
                if _key(operand, keys) == _key(slot, keys):
                    result.update_reads.add((id(addition), id(operand)))


def relative_updates(binding: Function, node: Node) -> RelativeUpdates:
    """The relative updates of node, run in binding (what its helper calls reach)."""
    keys = _reference_keys(node)
    result = RelativeUpdates()
    _overflow_guards(node, keys, result)
    candidates: dict[int, tuple[Operation, object, AccessKind]] = {}
    for ir in node.irs:
        helper = _helper_update(binding, ir)
        if helper is not None and isinstance(ir, (InternalCall, LibraryCall)):
            left, right, kind = helper
            operand = left if _key(left, keys) is not None else None
            if kind is AccessKind.WRITE_INCREMENT and operand is None:
                operand = right if _key(right, keys) is not None else None
            if operand is not None and _key(ir.lvalue, keys) is None:
                candidates[id(ir.lvalue)] = (ir, operand, kind)
        elif isinstance(ir, Binary) and ir.type in (BinaryType.ADDITION, BinaryType.SUBTRACTION):
            operand = _relative_operand(ir, keys)
            kind = relative_kind(ir)
            if operand is not None and kind is not None and _key(ir.lvalue, keys) is None:
                candidates[id(ir.lvalue)] = (ir, operand, kind)
        elif isinstance(ir, Assignment) and id(ir.rvalue) in candidates:
            update, operand, kind = candidates[id(ir.rvalue)]
            target = _key(ir.lvalue, keys)
            if target is not None and target == _key(operand, keys):
                result.update_reads.add((id(update), id(operand)))
                result.writes[ir] = kind
    return result
