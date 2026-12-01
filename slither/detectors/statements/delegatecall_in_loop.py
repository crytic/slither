from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import LowLevelCall, Operation
from slither.utils.output import Output
from slither.utils.call_path import call_path_info
from slither.utils.loops import operations_in_loops


def _is_delegatecall(_: Function, ir: Operation) -> bool:
    return isinstance(ir, LowLevelCall) and ir.function_name == "delegatecall"


class DelegatecallInLoop(AbstractDetector):
    """
    Detect the use of delegatecall inside a loop in a payable function
    """

    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "delegatecall-loop"
    HELP = "Payable functions using `delegatecall` inside a loop"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation/#payable-functions-using-delegatecall-inside-a-loop"

    WIKI_TITLE = "Payable functions using `delegatecall` inside a loop"
    WIKI_DESCRIPTION = "Detect the use of `delegatecall` inside a loop in a payable function."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract DelegatecallInLoop{

    mapping (address => uint256) balances;

    function bad(address[] memory receivers) public payable {
        for (uint256 i = 0; i < receivers.length; i++) {
            address(this).delegatecall(abi.encodeWithSignature("addBalance(address)", receivers[i]));
        }
    }

    function addBalance(address a) public payable {
        balances[a] += msg.value;
    }

}
```
When calling `bad` the same `msg.value` amount will be accredited multiple times."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """
Carefully check that the function called by `delegatecall` is not payable/doesn't use `msg.value`.
"""

    def visit_contract(self, contract: Contract) -> list[Output]:
        """"""
        results: list[Output] = []
        for binding, node, path in operations_in_loops(
            contract, _is_delegatecall, payable_only=True
        ):
            info: DETECTOR_INFO = [
                binding,
                " has delegatecall inside a loop in a payable function: ",
                node,
                "\n",
            ]
            lines, fields = call_path_info(path, node)
            results.append(self.generate_result(info + lines, fields))
        return results
