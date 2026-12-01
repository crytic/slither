"""
Module detecting missing events for critical contract parameters set by owners and used in access control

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
from slither.core.declarations.modifier import Modifier
from slither.core.solidity_types.elementary_type import ElementaryType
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


class MissingEventsAccessControl(AbstractDetector):
    """
    Missing events for critical contract parameters set by owners and used in access control
    """

    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.DERIVED_CONTRACTS

    ARGUMENT = "events-access"
    HELP = "Missing Events Access Control"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#missing-events-access-control"
    WIKI_TITLE = "Missing events access control"
    WIKI_DESCRIPTION = "Detect missing events for critical access control parameters"

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C {

  modifier onlyAdmin {
    if (msg.sender != owner) throw;
    _;
  }

  function updateOwner(address newOwner) onlyAdmin external {
    owner = newOwner;
  }
}
```
`updateOwner()` has no event, so it is difficult to track off-chain owner changes.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Emit an event for critical parameter changes."

    @staticmethod
    def _detect_missing_events(
        contract: Contract,
    ) -> list[tuple[FunctionContract, list[tuple[Node, StateVariable, Modifier]]]]:
        """
        Detects if critical contract parameters set by owners and used in access control are missing events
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
            # Heuristic-1: functions with critical operations are typically "protected". Skip unprotected functions.
            if function.is_constructor or not function.is_protected():
                continue

            # Heuristic-2: Critical operations are where state variables are written and tainted
            # Heuristic-3: Variables of interest are address type that are used in modifiers i.e. access control
            # Heuristic-4: Critical operations present but no events in the function is not a good practice
            for node in function.nodes:
                for sv in node.state_variables_written:
                    if is_tainted(sv, function) and sv.type == ElementaryType("address"):
                        for mod in function.contract.modifiers:
                            if sv in mod.state_variables_read:
                                nodes.append((node, sv, mod))
            if nodes:
                results.append((function, nodes))
        return results

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detect missing events for critical contract parameters set by owners and used in access control
        Returns:
            list: {'(function, node)'}
        """
        results: list[Output] = []
        missing_events = self._detect_missing_events(contract)
        for function, nodes in missing_events:
            info: DETECTOR_INFO = [function, " should emit an event for: \n"]
            flows = []
            for node, sv, _mod in nodes:
                info += ["\t- ", node, " \n"]
                flow = _written_flow(sv, node)
                if flow is not None:
                    info += [flow_description(flow)]
                    flows.append(flow_element(flow, node))
            res = self.generate_result(info, {"flow": flows} if flows else None)
            results.append(res)
        return results
