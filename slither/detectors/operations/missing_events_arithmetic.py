"""
Module detecting missing events for critical contract parameters set by owners and used in arithmetic

"""

from slither.analyses.data_dependency.data_dependency import (
    DATA_DEPENDENCY,
    is_tainted,
    taint_sources,
)
from slither.analyses.dataflow.explain import Flow, FlowRules, explain
from slither.core.cfg.node import Node
from slither.core.declarations.contract import Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types.elementary_type import ElementaryType, Int, Uint
from slither.core.variables.state_variable import StateVariable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations.event_call import EventCall
from slither.utils.output import Output, flow_description, flow_element


def _written_flow(sv: StateVariable, node: Node) -> Flow | None:
    """explain for is_tainted(sv, function): how the value node writes to sv depends on
    user input within the function."""
    function = node.function
    sources = taint_sources(function.compilation_unit)
    rules = FlowRules(expand_parameters=True, resolve_storage=False)
    return explain(sv, sources, function, rules, at=node)


class MissingEventsArithmetic(AbstractDetector):
    """
    Missing events for critical contract parameters set by owners and used in arithmetic
    """

    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.DERIVED_CONTRACTS

    ARGUMENT = "events-maths"
    HELP = "Missing Events Arithmetic"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#missing-events-arithmetic"
    WIKI_TITLE = "Missing events arithmetic"
    WIKI_DESCRIPTION = "Detect missing events for critical arithmetic parameters."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C {

    modifier onlyOwner {
        if (msg.sender != owner) throw;
        _;
    }

    function setBuyPrice(uint256 newBuyPrice) onlyOwner public {
        buyPrice = newBuyPrice;
    }

    function buy() external {
     ... // buyPrice is used to determine the number of tokens purchased
    }
}
```
`setBuyPrice()` does not emit an event, so it is difficult to track changes in the value of `buyPrice` off-chain.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Emit an event for critical parameter changes."

    @staticmethod
    def _detect_unprotected_use(
        contract: Contract, sv: StateVariable
    ) -> list[tuple[Node, FunctionContract]]:
        unprotected_functions = [
            function for function in contract.functions_declared if not function.is_protected()
        ]
        return [
            (node, function)
            for function in unprotected_functions
            for node in function.nodes
            if sv in node.state_variables_read
        ]

    def _detect_missing_events(
        self, contract: Contract
    ) -> list[
        tuple[
            FunctionContract, list[tuple[Node, StateVariable, list[tuple[Node, FunctionContract]]]]
        ]
    ]:
        """
        Detects if critical contract parameters set by owners and used in arithmetic are missing events
        :param contract: The contract to check
        :return: Functions with nodes of critical operations but no events
        """
        results = []

        for function in contract.functions_entry_points:
            nodes = []

            # Check for any events in the function or its callees and skip if found
            # Note: not checking if event corresponds to critical parameter
            if any(isinstance(ir, EventCall) for ir in function.all_slithir_operations()):
                continue

            # Ignore constructors and private/internal functions
            # Heuristic-1: functions writing to critical parameters are typically "protected".
            # Skip unprotected functions.
            if function.is_constructor or not function.is_protected():
                continue

            # Heuristic-2: Critical operations are where state variables are written and tainted
            # Heuristic-3: Variables of interest are int/uint types that are used (mostly in arithmetic)
            # in other unprotected functions
            # Heuristic-4: Critical operations present but no events in the function is not a good practice
            for node in function.nodes:
                for sv in node.state_variables_written:
                    if (
                        is_tainted(sv, function)
                        and isinstance(sv.type, ElementaryType)
                        and sv.type.type in Int + Uint
                    ):
                        used_nodes = self._detect_unprotected_use(contract, sv)
                        if used_nodes:
                            nodes.append((node, sv, used_nodes))

            if nodes:
                results.append((function, nodes))
        return results

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detect missing events for critical contract parameters set by owners and used in arithmetic
        Returns:
            list: {'(function, node)'}
        """
        results: list[Output] = []
        missing_events = self._detect_missing_events(contract)
        for function, nodes in missing_events:
            info: DETECTOR_INFO = [function, " should emit an event for: \n"]
            flows = []
            for node, sv, _ in nodes:
                info += ["\t- ", node, " \n"]
                flow = _written_flow(sv, node)
                if flow is not None:
                    info += [flow_description(flow)]
                    flows.append(flow_element(flow, node))
            res = self.generate_result(info, {"flow": flows} if flows else None)
            results.append(res)
        return results
