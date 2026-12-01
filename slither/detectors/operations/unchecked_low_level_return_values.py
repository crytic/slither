"""
Module detecting unused return values from low level
"""

from slither.detectors.abstract_detector import DetectorClassification
from slither.detectors.operations.unused_return_values import UnusedReturnValues
from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.slithir.operations import Assignment, LowLevelCall, Unpack
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import LocalIRVariable, TupleVariable
from slither.utils.value_checks import is_read


class UncheckedLowLevel(UnusedReturnValues):
    """
    If the return value of a low-level call is not checked, it might lead to losing ether
    """

    ARGUMENT = "unchecked-lowlevel"
    HELP = "Unchecked low-level calls"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#unchecked-low-level-calls"

    WIKI_TITLE = "Unchecked low-level calls"
    WIKI_DESCRIPTION = "The return value of a low-level call is not checked."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract MyConc{
    function my_func(address payable dst) public payable{
        dst.call.value(msg.value)("");
    }
}
```
The return value of the low-level call is not checked, so if the call fails, the Ether will be locked in the contract.
If the low level is used to prevent blocking operations, consider logging failed calls.
    """
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Ensure that the return value of a low-level call is checked or logged."

    def _is_instance(self, ir: Operation) -> bool:
        return isinstance(ir, LowLevelCall)

    def detect_unused_return_values(self, f: Function) -> list[Node]:
        """The nodes of the calls whose result is not read, or whose success flag is assigned
        to a local that is never read (`(bool ok, ) = dst.call("")`)."""
        nodes = super().detect_unused_return_values(f)
        return nodes + [node for node in _unread_success(f) if node not in nodes]


def _unread_success(function: Function) -> list[Node]:
    found: list[Node] = []
    for node in function.nodes:
        for ir in node.irs_ssa_of(LowLevelCall):
            if isinstance(ir.lvalue, TupleVariable):
                holders = [
                    step.lvalue
                    for step in function.ssa_uses(ir.lvalue)
                    if isinstance(step, Unpack) and step.index == 0
                ]
            else:
                holders = [
                    step.lvalue
                    for step in function.ssa_uses(ir.lvalue)
                    if isinstance(step, Assignment)
                ]
            if (
                holders
                and all(isinstance(holder, LocalIRVariable) for holder in holders)
                and not any(is_read(function, holder) for holder in holders)
            ):
                found.append(node)
    return found
