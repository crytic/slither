"""What the values a function returns are: msg.sender, tx.origin, a parameter (#2755).

`returned_values(binding)` gives, per return value, the one value it is on every path that
returns: a Solidity variable (`msg.sender`, `tx.origin`, `this`), a parameter of the
binding, or None when it is something else or differs between paths. It follows copies
(`address s = msg.sender; return s;`), conversions between address types (`payable(x)`),
merges whose every incoming value is the same, tuples, and internal and library calls
(`return _msgSender();`, `return id(msg.sender);`). Calls are resolved in the binding's
contract, so a function calling `_msgSender()` returns msg.sender in a contract inheriting
Context, and not in one where ERC2771Context overrides it.

`returns_source(binding, source)` lists the return values that are the source; with
`exact=False`, those whose value depends on it (data dependency: `msg.sender` on one branch
and the forwarded sender on the other, or a value computed from it).

Each binding is summarized once, by the shared interprocedural engine; recursive calls are
solved by its fixpoint iteration (the lattice, per return value, is: no value seen, one
value, any value).
"""

from collections.abc import Iterator
from dataclasses import dataclass

from slither.analyses.data_dependency.context_sensitive import local_dependencies
from slither.analyses.data_dependency.data_dependency import dependency_in_function
from slither.analyses.dataflow.interproc import GENERAL, CallContext, SummaryEngine, has_body
from slither.analyses.manager import Analysis
from slither.core.declarations.binding import inline_callee
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    InternalCall,
    LibraryCall,
    OperationWithLValue,
    Return,
    SSAResult,
    TypeConversion,
    Unpack,
)
from slither.slithir.utils.ssa_form import BlockParameter, SSAStep, ssa_sequence
from slither.slithir.variables import TupleVariable

Source = SolidityVariable | LocalVariable


@dataclass(frozen=True)
class _Any:
    """A value that is not one fixed source on every path."""


_ANY = _Any()
# None: no value seen yet (the bottom of the lattice)
Element = Source | _Any | None
Summary = tuple[Element, ...]


@dataclass(frozen=True)
class _Tuple:
    """The values of a call returning several, before they are unpacked."""

    elements: tuple[Element, ...]


Value = Element | _Tuple

_ADDRESS_TYPES = ("address", "address payable")


def _join(left: Element, right: Element) -> Element:
    if left is None:
        return right
    if right is None or left == right:
        return left
    return _ANY


def _join_all(left: Summary, right: Summary) -> Summary:
    return tuple(_join(a, b) for a, b in zip(left, right, strict=True))


def _join_values(left: Value, right: Value) -> Value:
    if left is None:
        return right
    if right is None:
        return left
    if isinstance(left, _Tuple) and isinstance(right, _Tuple):
        if len(left.elements) != len(right.elements):
            return _ANY
        return _Tuple(_join_all(left.elements, right.elements))
    if isinstance(left, _Tuple) or isinstance(right, _Tuple):
        return _ANY
    return _join(left, right)


def _element(value: Value) -> Element:
    return _ANY if isinstance(value, _Tuple) else value


def _lvalue(step: SSAStep) -> object:
    if isinstance(step, (BlockParameter, SSAResult, OperationWithLValue)):
        return step.lvalue
    return None


def _is_address_cast(ir: TypeConversion) -> bool:
    variable = ir.variable
    if not isinstance(variable, (Variable, SolidityVariable)):
        return False
    types = (ir.type, variable.type)
    return all(isinstance(t, ElementaryType) and str(t) in _ADDRESS_TYPES for t in types)


class _BodyValues:
    """The values of one binding's SSA versions, solved to a fixpoint (absent: no value)."""

    def __init__(self, engine: SummaryEngine[Summary], binding: Function) -> None:
        self.engine = engine
        self.binding = binding
        self.steps = [s for n in binding.nodes for s in ssa_sequence(n, binding.ssa_links)]
        self.defined = {_lvalue(s) for s in self.steps} - {None}
        self.values: dict[object, Value] = {}

    def solve(self) -> None:
        changed = True
        while changed:
            changed = False
            for step in self.steps:
                lvalue = _lvalue(step)
                if lvalue is None:
                    continue
                old = self.values.get(lvalue)
                new = _join_values(old, self._transfer(step))
                if new != old:
                    self.values[lvalue] = new
                    changed = True

    def read(self, value: object) -> Value:
        if isinstance(value, SolidityVariable):
            return value
        if value in self.defined:
            return self.values.get(value)
        return _ANY

    def _transfer(self, step: SSAStep) -> Value:
        if isinstance(step, BlockParameter):
            return self._block_parameter(step)
        if isinstance(step, Assignment):
            return self.read(step.rvalue)
        if isinstance(step, TypeConversion) and _is_address_cast(step):
            return self.read(step.variable)
        if isinstance(step, (InternalCall, LibraryCall)):
            return self._call(step)
        if isinstance(step, Unpack):
            return self._unpack(step)
        return _ANY

    def _unpack(self, step: Unpack) -> Value:
        packed = self.read(step.tuple)
        if isinstance(packed, _Tuple):
            elements = packed.elements
            return elements[step.index] if step.index < len(elements) else _ANY
        return packed if packed is None else _ANY

    def _block_parameter(self, step: BlockParameter) -> Value:
        if step.is_entry:
            parameter = step.lvalue.non_ssa_version
            if isinstance(parameter, LocalVariable) and parameter in self.binding.parameters:
                return parameter
            return _ANY
        joined: Value = None
        for argument in step.read:
            joined = _join_values(joined, self.read(argument))
        return joined

    def _call(self, ir: InternalCall | LibraryCall) -> Value:
        callee = inline_callee(self.binding, ir)
        if callee is None or not has_body(callee):
            return _ANY
        returned = tuple(self._in_caller(e, callee, ir) for e in self.engine.summary(callee))
        if isinstance(ir.lvalue, TupleVariable):
            return _Tuple(returned)
        return returned[0] if returned else _ANY

    def _in_caller(
        self, element: Element, callee: Function, ir: InternalCall | LibraryCall
    ) -> Element:
        """A callee's returned value as the caller sees it: a parameter is the argument."""
        if not isinstance(element, LocalVariable) or element not in callee.parameters:
            return element
        position = callee.parameters.index(element)
        if position >= len(ir.arguments):
            return _ANY
        return _element(self.read(ir.arguments[position]))

    def returned(self) -> Iterator[list[Element]]:
        """The values of each return statement, one per return value of the binding."""
        count = len(self.binding.returns)
        for step in self.steps:
            if not isinstance(step, Return):
                continue
            values = [self.read(v) for v in step.values]
            packed = values[0] if len(values) == 1 else None
            if count > 1 and isinstance(packed, _Tuple):
                yield list(packed.elements)
            else:
                yield [_element(v) for v in values]


class _ReturnedValues:
    """The summaries of the returned values, an InterproceduralAnalysis of the engine."""

    def __init__(self) -> None:
        self.engine: SummaryEngine[Summary] = SummaryEngine(self, k=0)

    def bottom_summary(self, function: Function, context: CallContext) -> Summary:
        return (None,) * len(function.returns)

    def join_summaries(self, left: Summary, right: Summary, widen: bool) -> Summary:
        return _join_all(left, right)

    def summarize(
        self, engine: SummaryEngine[Summary], function: Function, context: CallContext
    ) -> Summary:
        body = _BodyValues(engine, function)
        body.solve()
        summary = self.bottom_summary(function, context)
        for values in body.returned():
            if len(values) != len(summary):
                return (_ANY,) * len(summary)
            summary = _join_all(summary, tuple(values))
        return summary


RETURNED_VALUES: Analysis[_ReturnedValues] = Analysis(
    "returned-values", lambda _unit: _ReturnedValues()
)


def returned_values(binding: Function) -> tuple[Source | None, ...]:
    """What each value binding returns is on every path that returns: a Solidity variable
    (msg.sender, tx.origin, this), a parameter of binding, or None (another value, or values
    that differ between paths)."""
    if not has_body(binding):
        return (None,) * len(binding.returns)
    analysis = binding.compilation_unit.analyses.get(RETURNED_VALUES)
    summary = analysis.engine.summary(binding, GENERAL)
    return tuple(e if isinstance(e, (SolidityVariable, LocalVariable)) else None for e in summary)


def returns_source(binding: Function, source: Source, exact: bool = True) -> list[int]:
    """The indices of the values binding returns that are source (msg.sender, tx.origin, or a
    parameter of binding) on every path that returns. With exact=False, those whose value
    depends on source on some path (data dependency, through internal calls)."""
    if isinstance(source, LocalVariable) and source not in binding.parameters:
        raise ValueError(
            f"{source.name} is not a parameter of {binding.canonical_name}: pass a Solidity "
            "variable (msg.sender, tx.origin) or one of its parameters"
        )
    if exact:
        return [i for i, value in enumerate(returned_values(binding)) if value == source]
    return _dependent_returns(binding, source)


def _dependent_returns(binding: Function, source: Source) -> list[int]:
    count = len(binding.returns)
    found: set[int] = set()
    for node in binding.nodes:
        for ir in node.irs_ssa_of(Return):
            values = ir.values
            # A tuple returned whole (`return pair();`) stands for every value
            whole = len(values) == 1 and count > 1
            for position, value in enumerate(values):
                if _depends_on(binding, value, source):
                    found.update(range(count) if whole else [position])
    return sorted(found)


def _depends_on(binding: Function, value: object, source: Source) -> bool:
    if not isinstance(value, Variable):
        return value == source
    if isinstance(source, SolidityVariable):
        return dependency_in_function(value, [source], binding).direct
    # A parameter is a formal of the dependency summaries, whatever the callers pass
    _, formals = local_dependencies(binding, [value], None)
    position = binding.parameters.index(source)
    return any(formal.index == position for formal in formals)
