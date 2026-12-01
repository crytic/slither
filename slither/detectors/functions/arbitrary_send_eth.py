"""
Module detecting send to arbitrary address

To avoid FP, it does not report:
    - If msg.sender is used as index (withdraw situation)
    - If the function is protected
    - If the value sent is msg.value (repay situation)
    - If there is a call to transferFrom

TODO: dont report if the value is tainted by msg.value
"""

from typing import Any

from slither.analyses.data_dependency.data_dependency import (
    DATA_DEPENDENCY,
    is_dependent,
    is_tainted,
    taint_sources,
)
from slither.analyses.dataflow.explain import Flow, FlowRules, explain
from slither.core.cfg.node import Node
from slither.core.declarations import Function, Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.solidity_variables import (
    SolidityFunction,
    SolidityVariableComposed,
    SolidityVariable,
)
from slither.core.variables import Variable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.slithir.operations import (
    HighLevelCall,
    Index,
    LowLevelCall,
    Send,
    SolidityCall,
    Transfer,
)
from slither.core.variables.state_variable import StateVariable


from slither.utils.output import Output, flow_description, flow_element


def arbitrary_send(func: Function) -> bool | list[Node]:
    if func.is_protected():
        return []

    ret: list[Node] = []
    for node in func.nodes:
        func = node.function
        deps_target: Contract | Function = (
            func.contract if isinstance(func, FunctionContract) else func
        )
        for ir in node.irs:
            if isinstance(ir, SolidityCall):
                if ir.function == SolidityFunction("ecrecover(bytes32,uint8,bytes32,bytes32)"):
                    return False
            if isinstance(ir, Index):
                if ir.variable_right == SolidityVariableComposed("msg.sender"):
                    return False
                if is_dependent(
                    ir.variable_right,
                    SolidityVariableComposed("msg.sender"),
                    deps_target,
                ):
                    return False
            if isinstance(ir, (HighLevelCall, LowLevelCall, Transfer, Send)):
                if isinstance(ir, (HighLevelCall)):
                    called = ir.called_function
                    if called is not None:
                        if called.full_name == "transferFrom(address,address,uint256)":
                            return False
                if ir.call_value is None:
                    continue
                if ir.call_value == SolidityVariableComposed("msg.value"):
                    continue
                if isinstance(ir.destination, StateVariable) and ir.destination.is_immutable:
                    continue
                if is_dependent(
                    ir.call_value,
                    SolidityVariableComposed("msg.value"),
                    node,
                ):
                    continue

                if isinstance(ir.destination, (Variable, SolidityVariable)):
                    if is_tainted(ir.destination, node):
                        ret.append(node)

    return ret


def _destination_flow(node: Node) -> Flow | None:
    """How the destination of node's ether transfer came to depend on user input, under the
    rules of is_tainted with the node as context."""
    function = node.function
    sources = taint_sources(function.compilation_unit)
    rules = FlowRules(expand_parameters=True)
    for ir in node.irs:
        if isinstance(ir, (HighLevelCall, LowLevelCall, Transfer, Send)) and ir.call_value:
            destination = ir.destination
            if isinstance(destination, Variable):
                flow = explain(destination, sources, function, rules, at=node)
                if flow is not None:
                    return flow
    return None


def detect_arbitrary_send(
    contract: Contract,
) -> list[tuple[FunctionContract, list[Node]] | Any]:
    """
        Detect arbitrary send
    Args:
        contract (Contract)
    Returns:
        list((Function), (list (Node)))
    """
    ret = []
    for f in [f for f in contract.functions if f.contract_declarer == contract]:
        nodes = arbitrary_send(f)
        if nodes:
            ret.append((f, nodes))
    return ret


class ArbitrarySendEth(AbstractDetector):
    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.CONTRACTS
    ARGUMENT = "arbitrary-send-eth"
    HELP = "Functions that send Ether to arbitrary destinations"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#functions-that-send-ether-to-arbitrary-destinations"

    WIKI_TITLE = "Functions that send Ether to arbitrary destinations"
    WIKI_DESCRIPTION = "Unprotected call to a function sending Ether to an arbitrary address."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract ArbitrarySendEth{
    address destination;
    function setDestination(){
        destination = msg.sender;
    }

    function withdraw() public{
        destination.transfer(this.balance);
    }
}
```
Bob calls `setDestination` and `withdraw`. As a result he withdraws the contract's balance."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Ensure that an arbitrary user cannot withdraw unauthorized funds."

    def visit_contract(self, contract: Contract) -> list[Output]:
        """"""
        results: list[Output] = []
        arbitrary_send_result = detect_arbitrary_send(contract)
        for func, nodes in arbitrary_send_result:
            info = [func, " sends eth to arbitrary user\n"]
            info += ["\tDangerous calls:\n"]

            # sort the nodes to get deterministic results
            nodes.sort(key=lambda x: x.node_id)

            flows = []
            for node in nodes:
                info += ["\t- ", node, "\n"]
                flow = _destination_flow(node)
                if flow is not None:
                    info += [flow_description(flow)]
                    flows.append(flow_element(flow, node))

            res = self.generate_result(info, {"flow": flows} if flows else None)
            results.append(res)
        return results
