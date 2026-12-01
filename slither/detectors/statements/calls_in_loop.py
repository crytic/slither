from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output
from slither.slithir.operations import (
    HighLevelCall,
    LibraryCall,
    LowLevelCall,
    Operation,
    Send,
    Transfer,
)
from slither.utils.call_path import call_path_info
from slither.utils.loops import operations_in_loops


def _is_external_call(_: Function, ir: Operation) -> bool:
    return isinstance(ir, (LowLevelCall, HighLevelCall, Send, Transfer)) and not isinstance(
        ir, LibraryCall
    )


class MultipleCallsInLoop(AbstractDetector):
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "calls-loop"
    HELP = "Multiple calls in a loop"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation/#calls-inside-a-loop"

    WIKI_TITLE = "Calls inside a loop"
    WIKI_DESCRIPTION = "Calls inside a loop might lead to a denial-of-service attack."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract CallsInLoop{

    address[] destinations;

    constructor(address[] newDestinations) public{
        destinations = newDestinations;
    }

    function bad() external{
        for (uint i=0; i < destinations.length; i++){
            destinations[i].transfer(i);
        }
    }

}
```
If one of the destinations has a fallback function that reverts, `bad` will always revert."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Favor [pull over push](https://consensysdiligence.github.io/smart-contract-best-practices/development-recommendations/general/external-calls/#favor-pull-over-push-for-external-calls) strategy for external calls."

    def visit_contract(self, contract: Contract) -> list[Output]:
        """"""
        results: list[Output] = []
        for binding, node, path in operations_in_loops(contract, _is_external_call):
            info: DETECTOR_INFO = [
                binding,
                " has external calls inside a loop: ",
                node,
                "\n",
            ]
            lines, fields = call_path_info(path, node)
            results.append(self.generate_result(info + lines, fields))
        return results
