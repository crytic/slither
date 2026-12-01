from slither.core.cfg.node import Node
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.core.declarations import Contract, Function
from slither.core.declarations.binding import CallKind, call_of
from slither.utils.call_path import CallPath, call_path_info
from slither.utils.loops import step_into_loops
from slither.utils.output import Output
from slither.core.variables.state_variable import StateVariable

# The binding and node of each costly operation, with the path from the entry point to it
Result = list[tuple[Function, Node, CallPath]]


def detect_costly_operations_in_loop(contract: Contract) -> Result:
    ret: Result = []
    for f in contract.functions_entry_points:
        if f.is_implemented:
            costly_operations_in_loop(f, f.entry_point, 0, CallPath(f), ([], ret))

    return ret


def costly_operations_in_loop(
    binding: Function,
    node: Node | None,
    in_loop_counter: int,
    path: CallPath,
    walk: tuple[list[Node], Result],
) -> None:
    """Walk node of binding; walk is the nodes visited (shared) and the results"""
    visited, ret = walk
    if node is None:
        return

    if node in visited:
        return
    # shared visited
    visited.append(node)

    in_loop_counter, path = step_into_loops(node, in_loop_counter, path)

    if in_loop_counter > 0:
        for ir in node.irs:
            # Ignore Array/Mapping/Struct types for now
            if isinstance(ir.lvalue, StateVariable):
                ret.append((binding, ir.node, path))
                break
            call = call_of(binding, ir)
            internal = call is not None and call.kind is CallKind.INTERNAL
            callee = call.inline_callee if call is not None and internal else None
            if callee is not None:
                costly_operations_in_loop(
                    callee, callee.entry_point, in_loop_counter, path.call(node), walk
                )

    for son in node.sons:
        costly_operations_in_loop(binding, son, in_loop_counter, path, walk)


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
        values = detect_costly_operations_in_loop(contract)
        for func, node, path in values:
            info: DETECTOR_INFO = [func, " has costly operations inside a loop:\n"]
            info += ["\t- ", node, "\n"]
            lines, fields = call_path_info(path, node)
            results.append(self.generate_result(info + lines, fields))
        return results
