from slither.core.cfg.node import Node
from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.core.declarations import Contract
from slither.core.declarations.function import Function
from slither.core.solidity_types import Type
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import HighLevelCall, LowLevelCall
from slither.analyses.data_dependency.data_dependency import is_tainted
from slither.analyses.dataflow.explain import Flow, explain_tainted
from slither.slithir.interpreter.abi import is_dynamic
from slither.utils.output import Output, flow_description, flow_element


def _destination_flow(node: Node) -> Flow | None:
    """How the destination of node's gas-limited call came to depend on user input."""
    for ir in node.irs:
        if (
            isinstance(ir, (HighLevelCall, LowLevelCall))
            and ir.call_gas is not None
            and isinstance(ir.destination, Variable)
        ):
            flow = explain_tainted(ir.destination, node)
            if flow is not None:
                return flow
    return None


class ReturnBomb(AbstractDetector):
    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.CONTRACTS
    ARGUMENT = "return-bomb"
    HELP = "A low level callee may consume all callers gas unexpectedly."
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#return-bomb"

    WIKI_TITLE = "Return Bomb"
    WIKI_DESCRIPTION = "A low level callee may consume all callers gas unexpectedly."
    WIKI_EXPLOIT_SCENARIO = """
```solidity
//Modified from https://github.com/nomad-xyz/ExcessivelySafeCall
contract BadGuy {
    function youveActivateMyTrapCard() external pure returns (bytes memory) {
        assembly{
            revert(0, 1000000)
        }
    }
}

contract Mark {
    function oops(address badGuy) public{
        bool success;
        bytes memory ret;

        // Mark pays a lot of gas for this copy
        //(success, ret) = badGuy.call{gas:10000}(
        (success, ret) = badGuy.call(
            abi.encodeWithSelector(
                BadGuy.youveActivateMyTrapCard.selector
            )
        );

        // Mark may OOG here, preventing local state changes
        //importantCleanup();
    }
}

```
After Mark calls BadGuy bytes are copied from returndata to memory, the memory expansion cost is paid. This means that when using a standard solidity call, the callee can "returnbomb" the caller, imposing an arbitrary gas cost.
Callee unexpectedly makes the caller OOG.
"""

    WIKI_RECOMMENDATION = "Avoid unlimited implicit decoding of returndata."

    @staticmethod
    def is_dynamic_type(ty: Type) -> bool:
        """Whether ty is ABI-encoded with a dynamic size: bytes, string, dynamic arrays, and
        the arrays and structs holding one"""
        return is_dynamic(ty)

    def get_nodes_for_function(self, function: Function, contract: Contract) -> list[Node]:
        nodes: list[Node] = []

        calls: list[HighLevelCall | LowLevelCall] = [ir for _, ir in function.high_level_calls]
        calls += function.low_level_calls
        for ir in calls:
            destination = ir.destination
            # A contract destination (library call) cannot be tainted
            if not isinstance(destination, (Variable, SolidityVariable)) or not is_tainted(
                destination, contract
            ):
                # Only interested if the target address is controlled/tainted
                continue

            if isinstance(ir, HighLevelCall) and ir.called_function is not None:
                called = ir.called_function
                # in normal highlevel calls return bombs are _possible_
                # if the return type is dynamic and the caller tries to copy and decode large data
                has_dyn = False
                if called.return_type is not None and len(called.return_type) > 0:
                    has_dyn = any(self.is_dynamic_type(ty) for ty in called.return_type)

                if not has_dyn:
                    continue

            # If a gas budget was specified then the
            # user may not know about the return bomb
            if ir.call_gas is None:
                # if a gas budget was NOT specified then the caller
                # may already suspect the call may spend all gas?
                continue

            nodes.append(ir.node)
        # TODO: check that there is some state change after the call

        return nodes

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        for function in contract.functions_declared:
            nodes = self.get_nodes_for_function(function, contract)
            if nodes:
                info: DETECTOR_INFO = [
                    function,
                    " tries to limit the gas of an external call that controls implicit decoding\n",
                ]

                flows = []
                for node in sorted(nodes, key=lambda x: x.node_id):
                    info += ["\t", node, "\n"]
                    flow = _destination_flow(node)
                    if flow is not None:
                        info += [flow_description(flow)]
                        flows.append(flow_element(flow, node))

                res = self.generate_result(info, {"flow": flows} if flows else None)
                results.append(res)
        return results
