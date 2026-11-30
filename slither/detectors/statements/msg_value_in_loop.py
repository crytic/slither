from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Operation
from slither.core.declarations import SolidityVariableComposed
from slither.utils.output import Output
from slither.slithir.variables.constant import Constant
from slither.core.variables import Variable
from slither.core.expressions.literal import Literal

from slither.utils.loops import calls_stack_info, operations_in_loops


def _is_msg_value_compared_to_zero(ir: Operation) -> bool:
    if not ir.node.is_conditional():
        return False
    compared_to = ir.read[1] if ir.read[0] == SolidityVariableComposed("msg.value") else ir.read[0]
    if isinstance(compared_to, Constant) and compared_to.value == 0:
        return True
    return (
        isinstance(compared_to, Variable)
        and isinstance(compared_to.expression, Literal)
        and str(compared_to.expression.value) == "0"
    )


def _is_reportable_msg_value_use(ir: Operation) -> bool:
    if SolidityVariableComposed("msg.value") not in ir.read:
        return False
    # If we find a conditional expression with msg.value and is compared to 0 we don't report it
    return not _is_msg_value_compared_to_zero(ir)


class MsgValueInLoop(AbstractDetector):
    """
    Detect the use of msg.value inside a loop
    """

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

    def _detect(self) -> list[Output]:
        """"""
        results: list[Output] = []
        for c in self.compilation_unit.contracts_derived:
            for node, calls_stack in operations_in_loops(
                c, _is_reportable_msg_value_use, payable_only=True
            ):
                info: DETECTOR_INFO = [node.function, " use msg.value in a loop: ", node, "\n"]
                info += calls_stack_info(calls_stack)
                results.append(self.generate_result(info))
        return results
