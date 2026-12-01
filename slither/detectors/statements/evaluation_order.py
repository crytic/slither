"""
Module detecting expressions whose result depends on the order solc evaluates their operands in
"""

from dataclasses import dataclass, field
from logging import Logger
from typing import TYPE_CHECKING

from slither.core.cfg.node import Node
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.event import Event
from slither.core.declarations.function import Function
from slither.core.expressions.assignment_operation import (
    AssignmentOperation,
    AssignmentOperationType,
)
from slither.core.expressions.binary_operation import BinaryOperation
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.new_contract import NewContract
from slither.core.expressions.unary_operation import UnaryOperation
from slither.core.variables.variable import Variable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import (
    EventCall,
    HighLevelCall,
    LibraryCall,
    LowLevelCall,
    NewContract as New,
)
from slither.slithir.operations.operation import Operation
from slither.detectors.scope import Scope
from slither.utils.output import Output
from slither.visitors.slithir.evaluation_order import (
    WRITING_UNARY,
    binary_operands,
    call_operands,
    children,
)


if TYPE_CHECKING:
    from slither import Slither


@dataclass
class _Effects:
    """What evaluating an operand reads, writes, and whether it emits or calls other code."""

    reads: set[Variable] = field(default_factory=set)
    writes: set[Variable] = field(default_factory=set)
    observable: bool = False

    def add(self, other: "_Effects") -> None:
        self.reads |= other.reads
        self.writes |= other.writes
        self.observable |= other.observable

    def conflicts(self, other: "_Effects") -> bool:
        if self.observable and other.observable:
            return True
        return bool(self.writes & (other.reads | other.writes) or other.writes & self.reads)


def _target(expression: Expression) -> Variable | None:
    """The variable an assignment target belongs to: `a` in `a`, `a[i]` or `a.b`."""
    while isinstance(expression, (IndexAccess, MemberAccess)):
        expression = (
            expression.expressions[0]
            if isinstance(expression, IndexAccess)
            else (expression.expression)
        )
    if isinstance(expression, Identifier) and isinstance(expression.value, Variable):
        return expression.value
    return None


def _is_observable(ir: Operation) -> bool:
    """Whether ir has an effect outside the contract's storage: an event, a contract creation,
    or a call that may change state. A view or pure callee, a getter, a staticcall and an
    internal library function (whose operations are the caller's) have none."""
    if isinstance(ir, (EventCall, New)):
        return True
    if isinstance(ir, LowLevelCall):
        return ir.function_name != "staticcall"
    if not isinstance(ir, HighLevelCall):
        return False
    if ir.called_getter is not None:
        return False
    callee = ir.called_function
    if callee is None:
        return True
    if isinstance(ir, LibraryCall) and callee.visibility in ("internal", "private"):
        return False
    return not (callee.view or callee.pure)


class EvaluationOrder(AbstractDetector):
    """
    Detect expressions whose operands solc's pipelines evaluate in different orders, when the
    result depends on the order
    """

    # Every declaration once, those of contracts only inherited from included
    SCOPE = Scope.FUNCTION_DECLARATIONS
    LANGUAGE = "solidity"
    ARGUMENT = "evaluation-order"
    HELP = "Result depends on the order solc evaluates operands in"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#evaluation-order"

    WIKI_TITLE = "Evaluation order dependence"
    WIKI_DESCRIPTION = (
        "Solidity does not specify the order in which the operands of an expression are "
        "evaluated, and solc's two code generators disagree: the legacy code generator "
        "evaluates the operands of binary operators, the arguments of `addmod` and `mulmod` and "
        "the indexed arguments of events right to left, named arguments in the order of the "
        "parameters, and the arguments of an internal call before a callee that is a function "
        "value or the base of a function attached with `using for`; via-IR (`--via-ir`, "
        "`viaIR: true`) evaluates them left to right. This detector reports expressions in "
        "which one of these operands writes a variable another reads or writes, or two of them "
        "emit events or call other contracts: the code computes a different result, or "
        "produces effects in a different order, depending on how it is compiled. Slither "
        "follows the pipeline of the compilation (legacy when crytic-compile does not record "
        "it)."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Counter {
    uint256 public total;

    function bump() internal returns (uint256) {
        total += 1;
        return 1;
    }

    function f() external returns (uint256) {
        return bump() + total;
    }
}
```
With `total == 0`, `f()` returns 1 when compiled with the legacy code generator (`total` is read \
before `bump()` runs) and 2 when compiled via-IR. Switching the project to via-IR silently changes \
the result."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Evaluate operands with side effects in separate statements, storing their results in "
        "local variables, so the order is explicit."
    )

    def __init__(
        self, compilation_unit: SlitherCompilationUnit, slither: "Slither", logger: Logger
    ) -> None:
        super().__init__(compilation_unit, slither, logger)
        self._function_effects: dict[Function, _Effects] = {}

    def _called_effects(self, function: Function) -> _Effects:
        cached = self._function_effects.get(function)
        if cached is not None:
            return cached
        effects = _Effects(
            set(function.all_state_variables_read()), set(function.all_state_variables_written())
        )
        effects.observable = any(_is_observable(ir) for ir in function.all_slithir_operations())
        self._function_effects[function] = effects
        return effects

    def _callee_effects(self, call: CallExpression) -> _Effects:
        called = call.called
        value = called.value if isinstance(called, Identifier) else None
        if isinstance(value, Function):
            return self._called_effects(value)
        if call.attached_function is not None:
            return self._called_effects(call.attached_function)
        if isinstance(value, Event) or isinstance(called, NewContract):
            return _Effects(observable=True)
        if isinstance(called, MemberAccess):
            qualifiers = (called.type or "").split(" returns ")[0].split()
            calls_out = "external" in qualifiers or called.member_name in (
                "call",
                "transfer",
                "send",
            )
            return _Effects(
                observable=calls_out and not ("view" in qualifiers or "pure" in qualifiers)
            )
        return _Effects()

    def _effects(self, expression: Expression) -> _Effects:
        effects = _Effects()
        if isinstance(expression, Identifier) and isinstance(expression.value, Variable):
            effects.reads.add(expression.value)
        elif isinstance(expression, AssignmentOperation):
            target = _target(expression.expression_left)
            if target is not None:
                effects.writes.add(target)
                if expression.type is not AssignmentOperationType.ASSIGN:
                    effects.reads.add(target)
        elif isinstance(expression, UnaryOperation) and expression.type in WRITING_UNARY:
            target = _target(expression.expression)
            if target is not None:
                effects.writes.add(target)
                effects.reads.add(target)
        elif isinstance(expression, CallExpression):
            effects.add(self._callee_effects(expression))
        for child in children(expression):
            effects.add(self._effects(child))
        return effects

    def _depends_on_order(self, expression: Expression) -> bool:
        if isinstance(expression, BinaryOperation):
            legacy, via_ir = binary_operands(expression, True), binary_operands(expression, False)
        elif isinstance(expression, CallExpression):
            legacy, via_ir = call_operands(expression, True), call_operands(expression, False)
        else:
            return False
        if legacy == via_ir:
            return False
        effects = [self._effects(operand) for operand in via_ir]
        position = {id(operand): index for index, operand in enumerate(legacy)}
        for first in range(len(via_ir)):
            for second in range(first + 1, len(via_ir)):
                swapped = position[id(via_ir[first])] > position[id(via_ir[second])]
                if swapped and effects[first].conflicts(effects[second]):
                    return True
        return False

    def _node_dependence(self, node: Node) -> Expression | None:
        if node.is_yul or node.expression is None:
            return None
        pending = [node.expression]
        while pending:
            expression = pending.pop()
            if self._depends_on_order(expression):
                return expression
            pending += children(expression)
        return None

    def visit_function(self, function: Function) -> list[Output]:
        results: list[Output] = []
        for node in function.nodes:
            if self._node_dependence(node) is None:
                continue
            info: DETECTOR_INFO = [
                function,
                " evaluates operands in an order that depends on the solc pipeline: ",
                node,
                "\n",
            ]
            results.append(self.generate_result(info))
        return results
