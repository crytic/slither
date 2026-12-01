"""
Interprocedural value-set analysis (constants, intervals and nullness).

Functions are analysed on demand in call-string contexts whose entry abstraction is
the abstract value of each argument (constant propagation into callees). A summary
records whether the function can return normally, the values it returns, what its
normal exits imply for each argument (a `require(a != address(0))` in a helper or
a modifier makes the caller's argument non-zero) and, for a boolean result, what each
outcome implies for the arguments.
"""

from dataclasses import dataclass, field, replace

from typing import TYPE_CHECKING

from slither.analyses.constant_value import constant_variable
from slither.analyses.manager import Analysis
from slither.analyses.dataflow.engine import Solution, Strategy, solve
from slither.analyses.dataflow.interproc import GENERAL, CallContext, SummaryEngine
from slither.analyses.dataflow.ssa import parameter_versions
from slither.analyses.dataflow.value_transfer import (
    CallCheck,
    FunctionValues,
    ValueState,
    state_constant,
)
from slither.analyses.dataflow.values import TOP, AbstractValue
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.function import Function
from slither.core.declarations.modifier import Modifier
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import InternalCall, LibraryCall, Return
from slither.slithir.operations.operation import Operation
from slither.core.declarations.binding import inline_callee

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.declarations.contract import Contract

Values = tuple[AbstractValue, ...]


@dataclass(frozen=True)
class ValueSummary:
    reachable: bool = False
    returns: Values = ()
    params: Values = ()
    when_true: Values | None = None
    when_false: Values | None = None


def _join_values(left: Values | None, right: Values | None, widen: bool) -> Values | None:
    if left is None:
        return right
    if right is None:
        return left
    size = max(len(left), len(right))
    result = []
    for index in range(size):
        if index >= len(left) or index >= len(right):
            result.append(TOP)
        else:
            mine, theirs = left[index], right[index]
            result.append(mine.widen(theirs) if widen else mine.join(theirs))
    return tuple(result)


def join_summaries(left: ValueSummary, right: ValueSummary, widen: bool) -> ValueSummary:
    if not left.reachable:
        return right
    if not right.reachable:
        return left
    return ValueSummary(
        True,
        _join_values(left.returns, right.returns, widen) or (),
        _join_values(left.params, right.params, widen) or (),
        _join_values(left.when_true, right.when_true, widen),
        _join_values(left.when_false, right.when_false, widen),
    )


@dataclass
class ValueDriver:
    """Summaries on demand; `analyze` gives the fixpoint of a function as an entry point."""

    strategy: Strategy = Strategy.WTO
    k: int = 2
    engine: SummaryEngine[ValueSummary] = field(init=False)
    _solutions: dict[Function, tuple[FunctionValues, Solution[ValueState]]] = field(
        default_factory=dict
    )
    _constants: dict[StateVariable | TopLevelVariable, AbstractValue | None] = field(
        default_factory=dict
    )
    storage_values: dict[tuple["Contract", StateVariable], AbstractValue] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        self.engine = SummaryEngine(self, k=self.k)

    # region InterproceduralAnalysis

    def bottom_summary(self, function: Function, context: CallContext) -> ValueSummary:
        return ValueSummary()

    def join_summaries(self, left: ValueSummary, right: ValueSummary, widen: bool) -> ValueSummary:
        return join_summaries(left, right, widen)

    def summarize(
        self, engine: SummaryEngine[ValueSummary], function: Function, context: CallContext
    ) -> ValueSummary:
        analysis, solution = self._solve(function, context)
        return _summary(analysis, solution)

    # endregion

    def _solve(
        self, function: Function, context: CallContext
    ) -> tuple[FunctionValues, Solution[ValueState]]:
        analysis = FunctionValues(function, context, self)
        return analysis, solve(analysis, function, self.strategy)

    def analyze(self, function: Function) -> tuple[FunctionValues, Solution[ValueState]]:
        """Fixpoint of `function` called from outside (unknown arguments)."""
        cached = self._solutions.get(function)
        if cached is None:
            cached = self._solve(function, GENERAL)
            self._solutions[function] = cached
        return cached

    def state_constant(self, var: object) -> AbstractValue | None:
        """The value of `var` if it is a `constant` state or file-level variable that folds."""
        constant = constant_variable(var)
        if constant is None:
            return None
        if constant not in self._constants:
            self._constants[constant] = state_constant(constant)
        return self._constants[constant]

    def value_before(
        self, function: Function, node: Node, ir: Operation, var: object
    ) -> AbstractValue | None:
        """Value of `var` just before `ir` of function runs; None if the point is
        unreachable."""
        analysis, solution = self.analyze(function)
        state = solution.state_in(node)
        if state is None:
            return None
        before = analysis.run(node, state, ir)
        if before is None:
            return None
        return analysis.value(var, before.values)

    def value_in(self, function: Function, node: Node, var: object) -> AbstractValue | None:
        """Value of `var` when control reaches `node` of function; None if it is
        unreachable."""
        analysis, solution = self.analyze(function)
        state = solution.state_in(node)
        return None if state is None else analysis.value(var, state.values)

    def value_at_exit(self, function: Function, var: object) -> AbstractValue | None:
        """Value of `var` where `function` returns normally, on the paths through its
        definition; None if no such path returns. A revert rolls back what the path did,
        so a check before every normal exit covers an earlier use."""
        analysis, solution = self.analyze(function)
        result: AbstractValue | None = None
        for _, state in _normal_exits(function, solution):
            if var in analysis.defined and var not in state.values:
                continue
            value = analysis.value(var, state.values)
            result = value if result is None else result.join(value)
        return result

    def value_after(
        self, function: Function, node: Node, ir: Operation, var: object
    ) -> AbstractValue | None:
        """Value of `var` just after `ir` of function ran; None if the point is
        unreachable."""
        irs = node.irs_ssa
        position = next((i for i, op in enumerate(irs) if op is ir), None)
        if position is None or position + 1 >= len(irs):
            analysis, solution = self.analyze(function)
            state = solution.state_in(node)
            after = None if state is None else analysis.run(node, state, None)
            return None if after is None else analysis.value(var, after.values)
        return self.value_before(function, node, irs[position + 1], var)

    def apply_call(
        self,
        caller: FunctionValues,
        ir: InternalCall | LibraryCall,
        values: dict[Variable, AbstractValue],
    ) -> dict[Variable, AbstractValue] | None:
        callee = inline_callee(caller.function, ir)
        if callee is None:
            return values
        args = list(ir.arguments)
        entry = tuple(caller.value(arg, values) for arg in args)
        context = self.engine.callee_context(caller.context, ir, callee, entry)
        summary = self.engine.summary(callee, context)
        if not summary.reachable:
            return None
        result: dict[Variable, AbstractValue] | None = values
        for arg, implied in zip(args, summary.params, strict=False):
            if result is None:
                return None
            result = caller.refine(result, arg, implied)
        if result is None or ir.lvalue is None:
            return result
        lvalue = ir.lvalue
        result[lvalue] = summary.returns[0] if len(summary.returns) == 1 else TOP
        if summary.when_true is not None or summary.when_false is not None:
            caller.predicates[lvalue] = CallCheck(
                tuple(args), summary.when_true, summary.when_false
            )
        return result


def _summary(analysis: FunctionValues, solution: Solution[ValueState]) -> ValueSummary:
    function = analysis.function
    params = parameter_versions(function)
    summary = ValueSummary()
    for node, state in _normal_exits(function, solution):
        values = state.values
        returned = _returned(node)
        exit_summary = ValueSummary(
            True,
            tuple(analysis.value(v, values) for v in returned),
            tuple(_param_value(analysis, p, values) for p in params),
        )
        if len(returned) == 1:
            exit_summary = _with_outcomes(analysis, exit_summary, returned[0], values, params)
        else:
            exit_summary = replace(
                exit_summary, when_true=exit_summary.params, when_false=exit_summary.params
            )
        summary = join_summaries(summary, exit_summary, False)
    return summary


def _with_outcomes(
    analysis: FunctionValues,
    summary: ValueSummary,
    returned: object,
    values: dict[Variable, AbstractValue],
    params: list[Variable | None],
) -> ValueSummary:
    outcomes: list[Values | None] = []
    for truth in (True, False):
        refined = analysis.assume(dict(values), returned, truth, 0)
        if refined is None:
            outcomes.append(None)
        else:
            outcomes.append(tuple(_param_value(analysis, p, refined) for p in params))
    return ValueSummary(summary.reachable, summary.returns, summary.params, *outcomes)


def _param_value(
    analysis: FunctionValues, param: Variable | None, values: dict[Variable, AbstractValue]
) -> AbstractValue:
    return TOP if param is None else analysis.value(param, values)


def _normal_exits(
    function: Function, solution: Solution[ValueState]
) -> list[tuple[Node, ValueState]]:
    """States where control leaves normally: returns, or the placeholder of a modifier."""
    exits: list[tuple[Node, ValueState]] = []
    for node in solution.graph.nodes:
        if isinstance(function, Modifier):
            state = solution.state_in(node) if node.type is NodeType.PLACEHOLDER else None
        else:
            state = solution.state_out(node) if not solution.graph.successors[node] else None
        if state is not None:
            exits.append((node, state))
    return exits


def _returned(node: Node) -> list[object]:
    returns = node.irs_ssa_of(Return)
    return list(returns[0].values) if returns else []


# The value-set analysis of a compilation unit: the driver analyzes each function when first
# asked
VALUE_ANALYSIS: Analysis[ValueDriver] = Analysis("value-analysis", lambda _unit: ValueDriver())


def value_analysis(compilation_unit: "SlitherCompilationUnit") -> ValueDriver:
    """The value-set analysis of a compilation unit, computed lazily and shared."""
    return compilation_unit.analyses.get(VALUE_ANALYSIS)
