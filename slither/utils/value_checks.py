"""Whether a value is read, or checked, on the def-use chains of the SSA form: for the oracle
detectors (pyth-unchecked-*, chronicle-unchecked-price) and unchecked-lowlevel. The chains start
in a binding (the caller of the call) and follow its internal calls as it resolves them.

A value is checked when it, or a value computed from it, decides a branch or a revert: it is
compared, or it is the condition of a require, an assert or an if. The chains follow copies,
conversions and the arguments of internal calls into the callee.
"""

from collections.abc import Iterator

from slither.core.declarations import Function
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Condition,
    HighLevelCall,
    Index,
    InternalCall,
    LibraryCall,
    Member,
    SolidityCall,
    TypeConversion,
    Unpack,
)
from slither.core.declarations.binding import inline_callee
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.ssa_form import BlockParameter, SSAResult, SSAStep
from slither.slithir.variables import ReferenceVariable

_COMPARISONS = (
    BinaryType.LESS,
    BinaryType.GREATER,
    BinaryType.LESS_EQUAL,
    BinaryType.GREATER_EQUAL,
    BinaryType.EQUAL,
    BinaryType.NOT_EQUAL,
)
_CONDITIONS = (
    SolidityFunction("require(bool)"),
    SolidityFunction("require(bool,string)"),
    SolidityFunction("require(bool,error)"),
    SolidityFunction("assert(bool)"),
)

# A value of a function: the SSA variable, and the function whose SSA it belongs to
Value = tuple[Function, Variable]


def ssa_call(ir: HighLevelCall) -> HighLevelCall:
    """The SSA form of the high level call ir: the call at the same position in its node."""
    node = ir.node
    return node.irs_ssa_of(HighLevelCall)[node.irs_of(HighLevelCall).index(ir)]


def _copy(step: SSAStep) -> Variable | None:
    """The variable step copies its input into, if it is a copy (or a merge)."""
    if isinstance(step, (BlockParameter, SSAResult)):
        return step.lvalue
    if isinstance(step, Assignment) and not isinstance(step.lvalue, ReferenceVariable):
        return step.lvalue
    if isinstance(step, TypeConversion):
        return step.lvalue
    return None


def _into_callee(owner: Function, step: SSAStep, value: Variable) -> list[Value]:
    """The parameters of the internal or library callee of step, as owner (a binding) calls
    it, bound to value."""
    if not isinstance(step, Operation):
        return []
    callee = inline_callee(owner, step)
    if callee is None or not isinstance(step, (InternalCall, LibraryCall)):
        return []
    parameters = callee.parameters_ssa
    return [
        (callee, parameters[i])
        for i, argument in enumerate(step.arguments)
        if argument == value and i < len(parameters)
    ]


def copies(function: Function, value: Variable) -> Iterator[Value]:
    """value and the variables holding a copy of it, in function and in its internal callees."""
    seen: set[Value] = set()
    worklist: list[Value] = [(function, value)]
    while worklist:
        current = worklist.pop()
        if current in seen:
            continue
        seen.add(current)
        yield current
        owner, variable = current
        for step in owner.ssa_uses(variable):
            copied = _copy(step)
            if copied is not None:
                worklist.append((owner, copied))
            worklist += _into_callee(owner, step, variable)


def is_read(function: Function, value: Variable) -> bool:
    """Whether an operation reads value or a copy of it, other than to copy it."""
    return any(
        _copy(step) is None
        for owner, copy in copies(function, value)
        for step in owner.ssa_uses(copy)
    )


def _derived(step: SSAStep, value: Variable) -> Variable | None:
    """The variable step computes from value, if it is not a check."""
    copied = _copy(step)
    if copied is not None:
        return copied
    if isinstance(step, (Member, Index)) and step.variable_left == value:
        return step.lvalue
    if isinstance(step, Unpack):
        return step.lvalue
    if isinstance(step, Binary) and step.type not in _COMPARISONS:
        return step.lvalue
    return None


def _is_check(step: SSAStep) -> bool:
    if isinstance(step, Binary):
        return step.type in _COMPARISONS
    if isinstance(step, SolidityCall):
        return step.function in _CONDITIONS
    return isinstance(step, Condition)


def is_checked(function: Function, value: Variable) -> bool:
    """Whether value, or a value computed from it, is compared or decides a require, an assert
    or a branch, in function or in an internal callee it is passed to."""
    seen: set[Value] = set()
    worklist: list[Value] = [(function, value)]
    while worklist:
        current = worklist.pop()
        if current in seen:
            continue
        seen.add(current)
        owner, variable = current
        for step in owner.ssa_uses(variable):
            if _is_check(step):
                return True
            derived = _derived(step, variable)
            if derived is not None:
                worklist.append((owner, derived))
            worklist += _into_callee(owner, step, variable)
    return False
