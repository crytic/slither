"""
Value-set analysis transfer functions for one function.

Each SSA variable gets an `AbstractValue` (constants, interval, nullness). Branch
conditions, `require` and `assert` refine the operands of the comparisons they
test, including through `&&`, `||`, `!`, copies and value-preserving
conversions. Internal calls and modifiers are applied through summaries, so a check
done in a helper or a modifier refines the caller's argument. `revert` and failed
checks make the rest of the path unreachable (`None`), as does checked arithmetic whose
result never fits its type.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeVar

from slither.analyses.dataflow.graph import Direction
from slither.analyses.dataflow.interproc import CallContext, has_body
from slither.analyses.dataflow.ssa import (
    edge_bindings,
    parameter_versions,
    result_incoming,
)
from slither.analyses.dataflow.values import BOOL, NONZERO, TOP, AbstractValue, Nullness
from slither.analyses.storage_pointer.propagation import folded_constant
from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.scope import Scope
from slither.core.declarations import Contract, SolidityVariable
from slither.core.declarations.solidity_variables import SolidityCustomRevert
from slither.core.declarations.function import Function
from slither.core.solidity_types import ElementaryType, UserDefinedType
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Condition,
    HighLevelCall,
    InternalCall,
    Length,
    LibraryCall,
    NewContract,
    OperationWithLValue,
    ResultKind,
    SSAResult,
    SolidityCall,
    TypeConversion,
    Unary,
    UnaryType,
)
from slither.slithir.operations.codesize import CodeSize
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.ssa_form import BlockParameter, block_parameters, ssa_sequence
from slither.slithir.variables import Constant, StateIRVariable

if TYPE_CHECKING:
    from slither.analyses.dataflow.value_analysis import ValueDriver

NONZERO_SOURCES = {"msg.sender", "tx.origin", "this"}
REVERTS = {"revert()", "revert(string)", "revert(uint256,uint256)", "invalid()", "throw"}
CHECKS = {"require(bool)", "require(bool,string)", "require(bool,error)", "assert(bool)"}
NEGATED = {
    BinaryType.EQUAL: BinaryType.NOT_EQUAL,
    BinaryType.NOT_EQUAL: BinaryType.EQUAL,
    BinaryType.LESS: BinaryType.GREATER_EQUAL,
    BinaryType.GREATER_EQUAL: BinaryType.LESS,
    BinaryType.GREATER: BinaryType.LESS_EQUAL,
    BinaryType.LESS_EQUAL: BinaryType.GREATER,
}
COMPARISONS = set(NEGATED)
MAX_ASSUME_DEPTH = 16
T = TypeVar("T")


@dataclass(frozen=True)
class Compare:
    op: BinaryType
    left: object
    right: object


@dataclass(frozen=True)
class Logic:
    op: str
    operands: tuple[object, ...]


@dataclass(frozen=True)
class CallCheck:
    """A boolean returned by a call: what each outcome implies for the arguments."""

    args: tuple[object, ...]
    when_true: tuple[AbstractValue, ...] | None
    when_false: tuple[AbstractValue, ...] | None


Predicate = Compare | Logic | CallCheck


@dataclass(eq=True)
class ValueState:
    """Values of SSA variables. A missing variable is unconstrained, unless the function
    defines it, in which case the path did not define it yet (bottom)."""

    values: dict[Variable, AbstractValue] = field(default_factory=dict)
    defined: frozenset[Variable] = frozenset()

    def _missing(self, var: Variable) -> AbstractValue | None:
        return None if var in self.defined else TOP

    def join(self, other: "ValueState") -> "ValueState":
        return self._combine(other, widen=False)

    def widen(self, other: "ValueState") -> "ValueState":
        return self._combine(other, widen=True)

    def _combine(self, other: "ValueState", widen: bool) -> "ValueState":
        result: dict[Variable, AbstractValue] = {}
        for var in self.values.keys() | other.values.keys():
            mine = self.values.get(var, self._missing(var))
            theirs = other.values.get(var, self._missing(var))
            if mine is None or theirs is None:
                value = theirs if mine is None else mine
            else:
                value = mine.widen(theirs) if widen else mine.join(theirs)
            if value is not None and not (value.is_top and var not in self.defined):
                result[var] = value
        return ValueState(result, self.defined)

    def leq(self, other: "ValueState") -> bool:
        for var in self.values.keys() | other.values.keys():
            mine = self.values.get(var, self._missing(var))
            theirs = other.values.get(var, self._missing(var))
            if mine is None:
                continue
            if theirs is None or not mine.leq(theirs):
                return False
        return True


class FunctionValues:
    """Forward value-set analysis of one function in one calling context."""

    def __init__(self, function: Function, context: CallContext, driver: "ValueDriver") -> None:
        self.function = function
        self.context = context
        self.driver = driver
        self.predicates: dict[Variable, Predicate] = {}
        self.aliases = _alias_classes(function)
        self.code_owners = _code_owners(function)
        self.defined: frozenset[Variable] = frozenset(
            lvalue
            for node in function.nodes
            for step in ssa_sequence(node)
            if isinstance(lvalue := getattr(step, "lvalue", None), Variable)
        )

    @property
    def direction(self) -> Direction:
        return Direction.FORWARD

    def boundary(self, root: Node) -> ValueState:
        values: dict[Variable, AbstractValue] = {}
        entry = self.context.entry
        if isinstance(entry, tuple):
            for param, value in zip(parameter_versions(self.function), entry, strict=False):
                if param is not None and isinstance(value, AbstractValue) and not value.is_top:
                    values[param] = value
        return ValueState(values, self.defined)

    def transfer_node(self, node: Node, state: ValueState) -> ValueState | None:
        return self.run(node, state, None)

    def run(self, node: Node, state: ValueState, stop: Operation | None) -> ValueState | None:
        """Apply the node's operations, stopping before `stop` if given."""
        values: dict[Variable, AbstractValue] | None = dict(state.values)
        if node.ssa_entry_args is not None:
            self._bind_entry(node, values)
        for param in node.ssa_block_params:
            # Bound on the incoming edges; TOP if no predecessor defined an argument yet
            values.setdefault(param, TOP)
        for step in ssa_sequence(node):
            if step is stop or values is None:
                break
            if isinstance(step, SSAResult):
                values[step.lvalue] = self._result(step, values)
            elif not isinstance(step, BlockParameter):
                values = self.transfer_ir(node, step, values)
        if values is None:
            return None
        if node.type is NodeType.THROW:
            return None
        return ValueState(values, self.defined)

    def _bind_entry(self, node: Node, values: dict[Variable, AbstractValue]) -> None:
        """A state variable at entry joins its versions at the end of the functions."""
        for param in block_parameters(node):
            if isinstance(param.lvalue, StateIRVariable):
                values[param.lvalue] = self._join_values(param.read, values)

    def transfer_edge(self, source: Node, target: Node, state: ValueState) -> ValueState | None:
        """Refine by the branch condition, then bind the block parameters of `target`."""
        refined = self._refine_branch(source, target, state)
        bindings = edge_bindings(source, target)
        if refined is None or not bindings:
            return refined
        values = dict(refined.values)
        for param, arg in bindings:
            if arg in self.defined and arg not in values:
                continue
            values[param] = self.value(arg, values)
        return ValueState(values, self.defined)

    def _refine_branch(self, source: Node, target: Node, state: ValueState) -> ValueState | None:
        if source.type not in (NodeType.IF, NodeType.IFLOOP) or not source.irs_ssa:
            return state
        condition = source.irs_ssa[-1]
        if not isinstance(condition, Condition) or source.son_true is source.son_false:
            return state
        truth = target is source.son_true
        refined = self.assume(dict(state.values), condition.value, truth, 0)
        return None if refined is None else ValueState(refined, self.defined)

    # region operations

    def transfer_ir(
        self, node: Node, ir: Operation, values: dict[Variable, AbstractValue]
    ) -> dict[Variable, AbstractValue] | None:
        if isinstance(ir, SolidityCall):
            return self._solidity_call(ir, values)
        if isinstance(ir, (InternalCall, LibraryCall)) and has_body(ir.function):
            # a library function runs the same checks, inlined or through DELEGATECALL
            return self.driver.apply_call(self, ir, values)
        if _requires_code(node, ir) and isinstance(ir, HighLevelCall):
            # the call reverts on an account without code, so past it the target is non-zero
            refined = self.refine(values, ir.destination, NONZERO)
            if refined is None:
                return None
            values = refined
        if not isinstance(ir, OperationWithLValue) or ir.lvalue is None:
            return values
        result = self._evaluate(node, ir, values)
        if result is None:
            return None
        values[ir.lvalue] = result
        return values

    def _evaluate(
        self, node: Node, ir: Operation, values: dict[Variable, AbstractValue]
    ) -> AbstractValue | None:
        """The value of the lvalue of ir, or None if ir always reverts"""
        if isinstance(ir, Assignment):
            return self._assigned(ir, values)
        if isinstance(ir, TypeConversion):
            return self._conversion(ir, values)
        if isinstance(ir, Binary):
            return self._binary(ir, values)
        return self._other(ir)

    def _other(self, ir: Operation) -> AbstractValue:
        if isinstance(ir, Unary) and ir.type is UnaryType.BANG and ir.lvalue is not None:
            self.predicates[ir.lvalue] = Logic("!", (ir.rvalue,))
            return BOOL
        return NONZERO if isinstance(ir, NewContract) else TOP

    def _result(self, result: SSAResult, values: dict[Variable, AbstractValue]) -> AbstractValue:
        """A state variable a call may change is unknown; a weak or alias update joins the
        previous version and the pointer written through."""
        if result.kind is ResultKind.STATE:
            return TOP
        return self._join_values(result_incoming(result), values)

    def _join_values(
        self, operands: Iterable[object], values: dict[Variable, AbstractValue]
    ) -> AbstractValue:
        result: AbstractValue | None = None
        for operand in operands:
            if operand in self.defined and operand not in values:
                continue
            value = self.value(operand, values)
            result = value if result is None else result.join(value)
        return TOP if result is None else result

    def _assigned(self, ir: Assignment, values: dict[Variable, AbstractValue]) -> AbstractValue:
        value = self.value(ir.rvalue, values)
        if not _in_yul(ir):
            return value
        lvalue = ir.lvalue
        if isinstance(lvalue, StateIRVariable):
            # `sstore(x.slot, w)`: x is what the slot word holds at its offset
            return TOP
        if _same_type(lvalue, ir.rvalue):
            return value
        # Assembly copies the 256-bit word: the variable reads it through its own type
        return _reinterpret(value, type_bounds(getattr(lvalue, "type", None)))

    def _conversion(
        self, ir: TypeConversion, values: dict[Variable, AbstractValue]
    ) -> AbstractValue:
        source = ir.variable
        if isinstance(source, Constant):
            return _wrap(_constant(source), type_bounds(ir.type))
        if _preserves_value(ir):
            return self.value(source, values)
        return TOP

    def _binary(self, ir: Binary, values: dict[Variable, AbstractValue]) -> AbstractValue | None:
        lvalue = ir.lvalue
        op = ir.type
        if op in COMPARISONS:
            if lvalue is not None:
                self.predicates[lvalue] = Compare(op, ir.variable_left, ir.variable_right)
            return _compare(
                op, self.value(ir.variable_left, values), self.value(ir.variable_right, values)
            )
        if op in (BinaryType.ANDAND, BinaryType.OROR):
            if lvalue is not None:
                self.predicates[lvalue] = Logic(op.value, (ir.variable_left, ir.variable_right))
            return BOOL
        left = self.value(ir.variable_left, values)
        right = self.value(ir.variable_right, values)
        return _arithmetic(ir, left, right)

    def _solidity_call(
        self, ir: SolidityCall, values: dict[Variable, AbstractValue]
    ) -> dict[Variable, AbstractValue] | None:
        name = ir.function.name
        if name in REVERTS or isinstance(ir.function, SolidityCustomRevert):
            return None
        if name in CHECKS and ir.arguments:
            return self.assume(values, ir.arguments[0], True, 0)
        if ir.lvalue is not None:
            values[ir.lvalue] = TOP
        return values

    # endregion
    # region values and refinement

    def value(self, var: object, values: dict[Variable, AbstractValue]) -> AbstractValue:
        if isinstance(var, Constant):
            return _constant(var)
        if isinstance(var, SolidityVariable):
            return NONZERO if var.name in NONZERO_SOURCES else TOP
        if isinstance(var, Variable):
            constant = self.driver.state_constant(getattr(var, "non_ssa_version", None) or var)
            if constant is not None:
                return constant
            known = values.get(var)
            if known is not None and not known.is_top:
                return known
            bounds = type_bounds(var.type)
            return TOP if bounds is None else AbstractValue.interval(*bounds)
        return TOP

    def refine(
        self, values: dict[Variable, AbstractValue], var: object, constraint: AbstractValue
    ) -> dict[Variable, AbstractValue] | None:
        """Meet `var` (and the variables holding the same value) with `constraint`."""
        if not isinstance(var, Variable) or isinstance(var, Constant):
            if isinstance(var, Constant) and _constant(var).meet(constraint) is None:
                return None
            return values
        for member in self.aliases.get(var, (var,)):
            refined = self.value(member, values).meet(constraint)
            if refined is None and member is var:
                return None
            # A copy defined in a loop keeps the value of the previous iteration where its
            # definition does not dominate (a loop exit): there it is dead, not contradictory
            values[member] = TOP if refined is None else refined
            owner = self.code_owners.get(member)
            if refined is not None and refined.nullness is Nullness.NONZERO and owner is not None:
                # an account with code is not the zero address
                result = self.refine(values, owner, NONZERO)
                if result is None:
                    return None
                values = result
        return values

    def assume(
        self, values: dict[Variable, AbstractValue], condition: object, truth: bool, depth: int
    ) -> dict[Variable, AbstractValue] | None:
        """Refine `values` under the assumption that `condition` evaluates to `truth`."""
        constraint = AbstractValue.constant(1) if truth else AbstractValue.constant(0)
        refined = self.refine(values, condition, constraint)
        if refined is None or depth > MAX_ASSUME_DEPTH or not isinstance(condition, Variable):
            return refined
        predicate = self.predicates.get(condition)
        if isinstance(predicate, Compare):
            return self._assume_compare(refined, predicate, truth)
        if isinstance(predicate, Logic):
            return self._assume_logic(refined, predicate, truth, depth)
        if isinstance(predicate, CallCheck):
            return self._assume_call(refined, predicate, truth)
        return refined

    def _assume_logic(
        self, values: dict[Variable, AbstractValue], predicate: Logic, truth: bool, depth: int
    ) -> dict[Variable, AbstractValue] | None:
        if predicate.op == "!":
            return self.assume(values, predicate.operands[0], not truth, depth + 1)
        conjunction = (predicate.op == "&&") == truth
        if not conjunction:
            return values
        result: dict[Variable, AbstractValue] | None = values
        for operand in predicate.operands:
            if result is None:
                return None
            result = self.assume(result, operand, truth, depth + 1)
        return result

    def _assume_compare(
        self, values: dict[Variable, AbstractValue], predicate: Compare, truth: bool
    ) -> dict[Variable, AbstractValue] | None:
        op = predicate.op if truth else NEGATED[predicate.op]
        op, left, right = _as_less(op, predicate.left, predicate.right)
        left_value, right_value = self.value(left, values), self.value(right, values)
        left_bound, right_bound = _bounds(op, left_value, right_value)
        result = self.refine(values, left, left_bound)
        return None if result is None else self.refine(result, right, right_bound)

    def _assume_call(
        self, values: dict[Variable, AbstractValue], predicate: CallCheck, truth: bool
    ) -> dict[Variable, AbstractValue] | None:
        implied = predicate.when_true if truth else predicate.when_false
        if implied is None:
            return None
        result: dict[Variable, AbstractValue] | None = values
        for arg, value in zip(predicate.args, implied, strict=False):
            if result is None:
                return None
            result = self.refine(result, arg, value)
        return result

    # endregion


def _as_less(op: BinaryType, left: T, right: T) -> tuple[BinaryType, T, T]:
    """`a > b` as `b < a` and `a >= b` as `b <= a`; other comparisons unchanged."""
    if op is BinaryType.GREATER:
        return BinaryType.LESS, right, left
    if op is BinaryType.GREATER_EQUAL:
        return BinaryType.LESS_EQUAL, right, left
    return op, left, right


def _bounds(
    op: BinaryType, left: AbstractValue, right: AbstractValue
) -> tuple[AbstractValue, AbstractValue]:
    """Constraints implied on each side by `left op right` holding (`op` is ==, !=, < or
    <=, see `_as_less`)."""
    if op is BinaryType.EQUAL:
        return right, left
    if op is BinaryType.NOT_EQUAL:
        return _excluding(right), _excluding(left)
    strict = 1 if op is BinaryType.LESS else 0
    upper = None if right.high is None else right.high - strict
    lower = None if left.low is None else left.low + strict
    return AbstractValue.interval(None, upper), AbstractValue.interval(lower, None)


def _excluding(value: AbstractValue) -> AbstractValue:
    single = value.singleton
    if single is None:
        return TOP
    return TOP.exclude(single) or TOP


def _compare(op: BinaryType, left: AbstractValue, right: AbstractValue) -> AbstractValue:
    if _never_holds(op, left, right):
        return AbstractValue.constant(0)
    if _never_holds(NEGATED[op], left, right):
        return AbstractValue.constant(1)
    return BOOL


def _never_holds(op: BinaryType, left: AbstractValue, right: AbstractValue) -> bool:
    op, left, right = _as_less(op, left, right)
    holds = _bounds(op, left, right)
    return left.meet(holds[0]) is None or right.meet(holds[1]) is None


ARITHMETIC = {
    BinaryType.ADDITION: lambda a, b: a + b,
    BinaryType.SUBTRACTION: lambda a, b: a - b,
    BinaryType.MULTIPLICATION: lambda a, b: a * b,
}


def _arithmetic(ir: Binary, left: AbstractValue, right: AbstractValue) -> AbstractValue | None:
    operation = ARITHMETIC.get(ir.type)
    if operation is None or left.constants is None or right.constants is None:
        return _interval_arithmetic(ir, left, right)
    results = frozenset(operation(a, b) for a in left.constants for b in right.constants)
    return _fit(ir, AbstractValue.of_constants(results))


def _interval_arithmetic(
    ir: Binary, left: AbstractValue, right: AbstractValue
) -> AbstractValue | None:
    low = high = None
    if ir.type is BinaryType.ADDITION:
        low, high = _add(left.low, right.low), _add(left.high, right.high)
    elif ir.type is BinaryType.SUBTRACTION:
        low, high = _sub(left.low, right.high), _sub(left.high, right.low)
    else:
        return TOP
    return _fit(ir, AbstractValue.interval(low, high))


def _add(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else a + b


def _sub(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else a - b


def _fit(ir: Binary, value: AbstractValue) -> AbstractValue | None:
    """Keep a result within its type: checked arithmetic reverts (None if it always does),
    unchecked wraps."""
    bounds = type_bounds(ir.lvalue.type if ir.lvalue is not None else None)
    if bounds is None:
        return TOP
    low, high = bounds
    if value.low is not None and value.high is not None and low <= value.low <= value.high <= high:
        return value
    if ir.node.scope.is_checked:
        return value.meet(AbstractValue.interval(low, high))
    return TOP


def type_bounds(type_: object) -> tuple[int, int] | None:
    """Range of an integer or address type (None for every other type)."""
    if not isinstance(type_, ElementaryType):
        return None
    name = type_.name
    if name == "address":
        return 0, (1 << 160) - 1
    signed = name.startswith("int")
    if not (signed or name.startswith("uint")):
        return None
    bits = type_.size or 256
    if signed:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def state_constant(var: StateVariable) -> AbstractValue | None:
    """The value of a `constant` state variable of integer or address type, if it folds."""
    bounds = type_bounds(var.type)
    value = folded_constant(var)
    if bounds is None or value is None or not bounds[0] <= value <= bounds[1]:
        return None
    return AbstractValue.constant(value)


def _constant(var: Constant) -> AbstractValue:
    value = var.value
    if isinstance(value, bool):
        return AbstractValue.constant(int(value))
    if isinstance(value, int):
        return AbstractValue.constant(value)
    if value.startswith("0x"):
        try:
            return AbstractValue.constant(int(value, 16))
        except ValueError:
            return TOP
    return TOP


def _wrap(value: AbstractValue, bounds: tuple[int, int] | None) -> AbstractValue:
    """A constant converted to an integer type: out-of-range values wrap, as in uint256(-1)."""
    single = value.singleton
    if single is None or bounds is None:
        return value
    low, high = bounds
    if low <= single <= high:
        return value
    return AbstractValue.constant((single - low) % (high - low + 1) + low)


SAME_VALUE_TYPES = {"address", "uint160", "bytes20"}


def _preserves_value(ir: TypeConversion) -> bool:
    """Conversions that keep the integer value (and so its nullness)."""
    source_type = ir.variable.type if isinstance(ir.variable, Variable) else None
    source = _value_type_name(source_type) if source_type is not None else ""
    target = _value_type_name(ir.type)
    if source in SAME_VALUE_TYPES and target in SAME_VALUE_TYPES:
        return True
    return (
        source.startswith("uint") and target.startswith("uint") and _width(target) >= _width(source)
    )


def _value_type_name(type_: object) -> str:
    """The name of a type, with a contract type and `address payable` as `address`."""
    if isinstance(type_, UserDefinedType) and isinstance(type_.type, Contract):
        return "address"
    name = str(type_)
    return "address" if name == "address payable" else name


def _width(name: str) -> int:
    digits = name.removeprefix("uint")
    return int(digits) if digits.isdigit() else 256


def _alias_classes(function: Function) -> dict[Variable, tuple[Variable, ...]]:
    """SSA variables that always hold the same value (copies and value-preserving casts)."""
    parent: dict[Variable, Variable] = {}

    def find(var: Variable) -> Variable:
        while parent.get(var, var) is not var:
            var = parent[var]
        return var

    for left, right in _copies(function):
        parent[find(left)] = find(right)
    groups: dict[Variable, list[Variable]] = {}
    for var in parent:
        groups.setdefault(find(var), []).append(var)
    result: dict[Variable, tuple[Variable, ...]] = {}
    for root, members in groups.items():
        everything = tuple(dict.fromkeys([*members, root]))
        for member in everything:
            result[member] = everything
    return result


def _copies(function: Function) -> Iterable[tuple[Variable, Variable]]:
    for node in function.nodes:
        for ir in node.irs_ssa:
            lvalue = ir.lvalue if isinstance(ir, OperationWithLValue) else None
            if lvalue is None:
                continue
            if isinstance(ir, Assignment) and _is_plain(ir.rvalue) and _is_copy(ir):
                yield lvalue, ir.rvalue
            elif isinstance(ir, TypeConversion) and _is_plain(ir.variable) and _preserves_value(ir):
                yield lvalue, ir.variable


def _requires_code(node: Node, ir: Operation) -> bool:
    """A Solidity high-level call outside `try`: it reverts if its target has no code (the
    extcodesize check, or decoding empty return data). A library call targets the library,
    a `try` catches the failure, and a Vyper `extcall` may skip the check."""
    if not isinstance(ir, HighLevelCall) or isinstance(ir, LibraryCall):
        return False
    return node.type is not NodeType.TRY and node.compilation_unit.is_solidity


def _code_owners(function: Function) -> dict[Variable, object]:
    """Variables holding the code size of an address (`a.code.length`, `extcodesize(a)`)."""
    code_of: dict[object, object] = {}
    owners: dict[Variable, object] = {}
    for node in function.nodes:
        for ir in node.irs_ssa:
            if isinstance(ir, SolidityCall) and ir.function.name == "code(address)":
                if ir.lvalue is not None and ir.arguments:
                    code_of[ir.lvalue] = ir.arguments[0]
            elif isinstance(ir, Length) and ir.value in code_of and ir.lvalue is not None:
                owners[ir.lvalue] = code_of[ir.value]
            elif isinstance(ir, CodeSize) and ir.lvalue is not None:
                owners[ir.lvalue] = ir.value
    return owners


def _in_yul(ir: Operation) -> bool:
    scope = getattr(ir.node, "scope", None)
    return isinstance(scope, Scope) and scope.is_yul


def _same_type(left: object, right: object) -> bool:
    return str(getattr(left, "type", None)) == str(getattr(right, "type", None))


def _is_copy(ir: Assignment) -> bool:
    """Outside assembly an assignment copies the value; in assembly, only between variables of
    the same type, and not to a state variable (the slot word)."""
    if not _in_yul(ir):
        return True
    return not isinstance(ir.lvalue, StateIRVariable) and _same_type(ir.lvalue, ir.rvalue)


def _reinterpret(value: AbstractValue, bounds: tuple[int, int] | None) -> AbstractValue:
    """A value as a word read through another integer type."""
    if bounds is None:
        return TOP
    low, high = bounds
    if value.low is not None and value.high is not None and low <= value.low <= value.high <= high:
        return value
    single = value.singleton
    if single is not None:
        return AbstractValue.constant((single - low) % (high - low + 1) + low)
    return AbstractValue.interval(low, high)


def _is_plain(var: object) -> bool:
    return isinstance(var, Variable) and not isinstance(var, Constant)
