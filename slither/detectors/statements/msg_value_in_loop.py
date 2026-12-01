from functools import partial

from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.analyses.dataflow.value_analysis import VALUE_ANALYSIS, ValueDriver, value_analysis
from slither.slithir.operations import Operation
from slither.core.declarations import SolidityVariableComposed
from slither.utils.output import Output

from slither.utils.call_path import call_path_info
from slither.utils.loops import operations_in_loops


_MSG_VALUE = SolidityVariableComposed("msg.value")


def _reads_msg_value(ir: Operation) -> bool:
    return _MSG_VALUE in ir.read


def _is_msg_value_compared_to_zero(driver: ValueDriver, binding: Function, ir: Operation) -> bool:
    """ir, in a condition, reads msg.value with a value the analysis proves to be 0 (`if
    (msg.value == 0)`, a local or a constant holding 0)."""
    node = ir.node
    if not node.is_conditional():
        return False
    # The SSA operation of ir: the one reading msg.value at the same position
    reading = [op for op in node.irs if _reads_msg_value(op)]
    reading_ssa = [op for op in node.irs_ssa if _reads_msg_value(op)]
    if len(reading) != len(reading_ssa):
        return False
    ssa = reading_ssa[reading.index(ir)]
    others = [value for value in ssa.read if value != _MSG_VALUE]
    if len(others) != 1:
        return False
    value = driver.value_before(binding, node, ssa, others[0])
    return value is not None and value.constants == frozenset({0})


def _is_reportable_msg_value_use(driver: ValueDriver, binding: Function, ir: Operation) -> bool:
    if not _reads_msg_value(ir):
        return False
    # If we find a conditional expression with msg.value and is compared to 0 we don't report it
    return not _is_msg_value_compared_to_zero(driver, binding, ir)


class MsgValueInLoop(AbstractDetector):
    """
    Detect the use of msg.value inside a loop
    """

    SCOPE = Scope.DERIVED_CONTRACTS
    ANALYSES = (VALUE_ANALYSIS,)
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
        driver = value_analysis(self.compilation_unit)
        for binding, node, path in operations_in_loops(
            contract, partial(_is_reportable_msg_value_use, driver), payable_only=True
        ):
            info: DETECTOR_INFO = [binding, " use msg.value in a loop: ", node, "\n"]
            lines, fields = call_path_info(path, node)
            results.append(self.generate_result(info + lines, fields))
        return results
