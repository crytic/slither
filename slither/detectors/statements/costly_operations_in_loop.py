from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.core.cfg.node import Node
from slither.core.declarations import Contract, Function
from slither.utils.call_path import call_path_info
from slither.utils.loops import operations_in_loops
from slither.utils.output import Output
from slither.slithir.operations import Operation
from slither.core.variables.state_variable import StateVariable


def _writes_state(_: Function, ir: Operation) -> bool:
    # Ignore Array/Mapping/Struct types for now
    return isinstance(ir.lvalue, StateVariable)


def _runs_again(node: Node) -> bool:
    """Whether a path from node comes back to it: false for a write followed by a return or
    a break out of every loop, which runs once (crytic/slither#1338)"""
    seen: set[Node] = set()
    worklist = list(node.sons)
    while worklist:
        current = worklist.pop()
        if current is node:
            return True
        if current not in seen:
            seen.add(current)
            worklist += current.sons
    return False


class CostlyOperationsInLoop(AbstractDetector):
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "costly-loop"
    HELP = "Costly operations in a loop"
    IMPACT = DetectorClassification.INFORMATIONAL
    # Overall the detector seems precise, but it does not take into account
    # case where there are external calls or internal calls that might read the state
    # variable changes. In these cases the optimization should not be applied
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#costly-operations-inside-a-loop"

    WIKI_TITLE = "Costly operations inside a loop"
    WIKI_DESCRIPTION = (
        "Costly operations inside a loop might waste gas, so optimizations are justified."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract CostlyOperationsInLoop{

    uint loop_count = 100;
    uint state_variable=0;

    function bad() external{
        for (uint i=0; i < loop_count; i++){
            state_variable++;
        }
    }

    function good() external{
      uint local_variable = state_variable;
      for (uint i=0; i < loop_count; i++){
        local_variable++;
      }
      state_variable = local_variable;
    }
}
```
Incrementing `state_variable` in a loop incurs a lot of gas because of expensive `SSTOREs`, which might lead to an `out-of-gas`."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Use a local variable to hold the loop computation result."

    def visit_contract(self, contract: Contract) -> list[Output]:
        """"""
        results: list[Output] = []
        # A write in a helper may run on each iteration of the caller's loop: only a node in
        # the loop of its own function is known to run once
        values = [
            (binding, node, path)
            for binding, node, path in operations_in_loops(contract, _writes_state)
            if path.through_calls or _runs_again(node)
        ]
        for binding, node, path in values:
            info: DETECTOR_INFO = [binding, " has costly operations inside a loop:\n"]
            info += ["\t- ", node, "\n"]
            lines, fields = call_path_info(path, node)
            results.append(self.generate_result(info + lines, fields))
        return results
