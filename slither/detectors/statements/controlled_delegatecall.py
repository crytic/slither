from slither.analyses.data_dependency.data_dependency import is_tainted
from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.analyses.dataflow.explain import Flow, explain_tainted
from slither.core.variables.variable import Variable
from slither.slithir.operations import LowLevelCall
from slither.core.cfg.node import Node
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output, flow_description, flow_element


def controlled_delegatecall(function: FunctionContract) -> list[Node]:
    ret = []
    for ir in function.low_level_calls:
        if ir.function_name in [
            "delegatecall",
            "callcode",
        ]:
            if is_tainted(ir.destination, function.contract, ignore_constructor_parameters=True):
                ret.append(ir.node)
    return ret


def _destination_flow(node: Node) -> Flow | None:
    """How the destination of node's delegatecall came to depend on user input, under the
    rules of the decision."""
    for ir in node.irs:
        if isinstance(ir, LowLevelCall) and isinstance(ir.destination, Variable):
            flow = explain_tainted(ir.destination, node, ignore_constructor_parameters=True)
            if flow is not None:
                return flow
    return None


class ControlledDelegateCall(AbstractDetector):
    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "controlled-delegatecall"
    HELP = "Controlled delegatecall destination"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#controlled-delegatecall"

    WIKI_TITLE = "Controlled Delegatecall"
    WIKI_DESCRIPTION = "`Delegatecall` or `callcode` to an address controlled by the user."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Delegatecall{
    function delegate(address to, bytes data){
        to.delegatecall(data);
    }
}
```
Bob calls `delegate` and delegates the execution to his malicious contract. As a result, Bob withdraws the funds of the contract and destructs it."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Avoid using `delegatecall`. Use only trusted destinations."

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        for f in contract.functions:
            # If its an upgradeable proxy, do not report protected function
            # As functions to upgrades the destination lead to too many FPs
            if contract.is_upgradeable_proxy and f.is_protected():
                continue
            nodes = controlled_delegatecall(f)
            if nodes:
                func_info: DETECTOR_INFO = [
                    f,
                    " uses delegatecall to a input-controlled function id\n",
                ]

                for node in nodes:
                    node_info: DETECTOR_INFO = func_info + ["\t- ", node, "\n"]
                    flow = _destination_flow(node)
                    additional_fields = None
                    if flow is not None:
                        node_info += [flow_description(flow)]
                        additional_fields = {"flow": [flow_element(flow, node)]}
                    res = self.generate_result(node_info, additional_fields)
                    results.append(res)
        return results
