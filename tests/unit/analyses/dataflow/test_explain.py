"""The flow a finding prints explains the dependency that decided it (crytic/slither#2563)."""

from slither.analyses.data_dependency.data_dependency import dependency_in_function
from slither.analyses.dataflow.explain import Flow, FlowRules, explain
from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.variable import Variable
from slither.detectors.operations.block_timestamp import Timestamp
from slither.slithir.operations import OperationWithLValue

TIMESTAMP = [SolidityVariableComposed("block.timestamp")]

SOURCE = """
interface IOracle { function quote(uint256 at) external view returns (uint256); }
contract T {
    uint256 deadline;
    IOracle oracle;
    uint256 margin;
    function _now() internal view returns (uint256) { return block.timestamp; }
    function _later(uint256 d) internal view returns (uint256) {
        uint256 n = _now();
        return n + d;
    }
    function set(uint256 d) external { deadline = _later(d); }
    function expired() external view returns (bool) {
        uint256 limit = deadline;
        return limit < 100;
    }
    function _check(uint256 at) internal view returns (bool) { return at > margin; }
    function viaParameter() external view returns (bool) { return _check(block.timestamp); }
    function quoted() external view returns (bool) {
        uint256 price = oracle.quote(block.timestamp);
        return price > 10;
    }
    function constant_() external pure returns (bool) {
        uint256 c = 5;
        return c > 1;
    }
}
"""


def _variables(function: Function) -> list[Variable]:
    return [*function.parameters, *function.local_variables, *function.state_variables_read]


def _step_depends(node: Node, through_external_calls: bool) -> bool:
    """Whether a value node defines, or reads, depends on block.timestamp in node's function."""
    for ir in node.irs_ssa:
        if any(read in TIMESTAMP for read in ir.read):
            return True
        if isinstance(ir, OperationWithLValue) and isinstance(ir.lvalue, Variable):
            found = dependency_in_function(
                ir.lvalue, TIMESTAMP, node.function, through_external_calls
            )
            if found.direct or found.call_sites:
                return True
    return False


def _check_flow(flow: Flow, through_external_calls: bool) -> None:
    assert flow.source in TIMESTAMP
    for step in flow.steps:
        assert _step_depends(step.node, through_external_calls), step.node.source_text


def test_flow_exists_exactly_when_the_dependency_does(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        contract = slither.get_contract_from_name("T")[0]
        checked = 0
        for function in contract.functions:
            for variable in _variables(function):
                for through in (True, False):
                    dependency = dependency_in_function(variable, TIMESTAMP, function, through)
                    rules = FlowRules(through_external_calls=through)
                    if dependency.direct:
                        flow = explain(variable, TIMESTAMP, function, rules)
                        assert flow is not None, (function.name, variable.name)
                        _check_flow(flow, through)
                        checked += 1
                    elif dependency.call_sites:
                        flow = explain(variable, TIMESTAMP, function, rules, dependency.call_sites)
                        assert flow is not None, (function.name, variable.name)
                        calls = [step.node for step in flow.steps if step.kind == "call"]
                        assert calls and calls[0] in dependency.call_sites
                        _check_flow(flow, through)
                        checked += 1
                    else:
                        assert explain(variable, TIMESTAMP, function, rules) is None, (
                            function.name,
                            variable.name,
                        )
        assert checked >= 6


def test_flow_respects_the_opaque_call_rule(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        quoted = slither.get_contract_from_name("T")[0].get_function_from_signature("quoted()")
        price = next(v for v in quoted.local_variables if v.name == "price")
        assert explain(price, TIMESTAMP, quoted, FlowRules()) is not None
        assert explain(price, TIMESTAMP, quoted, FlowRules(through_external_calls=False)) is None


def test_reported_timestamp_flows(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        slither.register_detector(Timestamp)
        results = slither.run_detectors()[0]
        by_function = {
            result["elements"][0]["name"]: result["additional_fields"]["flow"] for result in results
        }
        # The oracle's answer does not depend on the timestamp it was given
        assert set(by_function) == {"expired", "_check"}
        [expired] = by_function["expired"]
        assert expired["source"] == "block.timestamp"
        assert [(s["name"], s["additional_fields"]["flow_kind"]) for s in expired["steps"]] == [
            ("block.timestamp", "source"),
            ("n = _now()", "return"),
            ("n + d", "flow"),
            ("deadline = _later(d)", "store"),
            ("limit = deadline", "flow"),
        ]
        [via] = by_function["_check"]
        assert [(s["name"], s["additional_fields"]["flow_kind"]) for s in via["steps"]] == [
            ("_check(block.timestamp)", "call")
        ]


def test_walk_visits_each_value_of_a_cycle_once(slither_from_solidity_source, monkeypatch) -> None:
    """A layered graph whose values all lead back to the root, still being walked, and to both
    values of the next layer: without the failures that reached the root kept until the root
    fails, each layer doubles the walks of the next (2^LAYERS)."""
    from collections import Counter

    from slither.analyses.dataflow import explain as module

    layers = 12
    graph: dict[str, list[str]] = {"root": ["a0", "b0"]}
    for i in range(layers):
        following = [f"a{i + 1}", f"b{i + 1}"] if i + 1 < layers else []
        graph[f"a{i}"] = ["root", *following]
        graph[f"b{i}"] = ["root", *following]
    visits: Counter = Counter()

    def walk_definition(self, function, value, depth):
        visits[value] += 1
        for successor in graph[value]:
            found = self.walk(function, successor, depth + 1)
            if found is not None:
                return found
        return None

    monkeypatch.setattr(module, "_MAX_DEPTH", 10 * layers)
    monkeypatch.setattr(module._Witness, "_walk_definition", walk_definition)
    monkeypatch.setattr(module._Witness, "contains", lambda self, function, value: True)
    witness = module._Witness(frozenset(), FlowRules(), frozenset())
    with slither_from_solidity_source("contract C { function f() public {} }") as slither:
        # The graph stands for the values of f
        function = slither.get_contract_from_name("C")[0].functions[0]
        assert witness.walk(function, "root", 0) is None
        assert max(visits.values()) == 1, visits.most_common(3)
        # The component failed as a whole: every value is cached, none is walked again
        assert witness.walk(function, "b5", 0) is None
        assert visits["b5"] == 1
