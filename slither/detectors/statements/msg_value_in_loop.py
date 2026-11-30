from slither.core.declarations import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Assignment, Operation, OperationWithLValue
from slither.core.declarations import Function, SolidityVariableComposed
from slither.utils.output import Output
from slither.slithir.variables.constant import Constant
from slither.core.variables.local_variable import LocalVariable

from slither.utils.loops import calls_stack_info, operations_in_loops


def _is_zero(value: object, function: Function) -> bool:
    """value is the constant 0, or a local variable function only ever assigns 0 to."""
    if isinstance(value, Constant):
        return value.value == 0
    if not isinstance(value, LocalVariable):
        return False
    assignments = [
        ir
        for node in function.nodes
        for ir in node.irs
        if isinstance(ir, OperationWithLValue) and ir.lvalue == value
    ]
    return bool(assignments) and all(
        isinstance(ir, Assignment) and isinstance(ir.rvalue, Constant) and ir.rvalue.value == 0
        for ir in assignments
    )


def _is_msg_value_compared_to_zero(ir: Operation) -> bool:
    if not ir.node.is_conditional():
        return False
    compared_to = ir.read[1] if ir.read[0] == SolidityVariableComposed("msg.value") else ir.read[0]
    function = ir.node.function
    return isinstance(function, Function) and _is_zero(compared_to, function)


def _is_reportable_msg_value_use(ir: Operation) -> bool:
    if SolidityVariableComposed("msg.value") not in ir.read:
        return False
    # If we find a conditional expression with msg.value and is compared to 0 we don't report it
    return not _is_msg_value_compared_to_zero(ir)


class MsgValueInLoop(AbstractDetector):
    """
    Detect the use of msg.value inside a loop
    """

    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "msg-value-loop"
    HELP = "msg.value inside a loop"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation/#msgvalue-inside-a-loop"

    WIKI_TITLE = "`msg.value` inside a loop"
    WIKI_DESCRIPTION = "Detect the use of `msg.value` inside a loop."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract MsgValueInLoop{

    mapping (address => uint256) balances;

    function bad(address[] memory receivers) public payable {
        for (uint256 i=0; i < receivers.length; i++) {
            balances[receivers[i]] += msg.value;
        }
    }

}
```
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """
Provide an explicit array of amounts alongside the receivers array, and check that the sum of all amounts matches `msg.value`.
"""

    def visit_contract(self, contract: Contract) -> list[Output]:
        """"""
        results: list[Output] = []
        for node, calls_stack in operations_in_loops(
            contract, _is_reportable_msg_value_use, payable_only=True
        ):
            info: DETECTOR_INFO = [node.function, " use msg.value in a loop: ", node, "\n"]
            info += calls_stack_info(calls_stack)
            results.append(self.generate_result(info))
        return results
