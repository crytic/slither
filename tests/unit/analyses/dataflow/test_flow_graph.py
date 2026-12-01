"""Data flow retained as a graph (crytic/slither#2563)."""

from slither.analyses.access_path import AccessPath
from slither.analyses.dataflow.flow_graph import data_flow_graph, non_ssa
from slither.slithir.operations import Assignment

ISSUE_1742 = """
contract A {
    uint a;
    uint b;
    function f(uint x) internal returns (uint) { return x; }
    function test1(uint paramA) public { a = f(paramA); }
    function test2(uint paramB) public { b = f(paramB); }
}
"""


def test_explain_matches_calls_and_returns(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(ISSUE_1742) as slither:
        contract = slither.get_contract_from_name("A")[0]
        graph = data_flow_graph(slither.compilation_units[0])
        a = contract.get_state_variable_from_name("a")
        param_a = contract.get_function_from_signature("test1(uint256)").parameters[0]
        param_b = contract.get_function_from_signature("test2(uint256)").parameters[0]
        chain = graph.explain(a, param_a)
        assert chain is not None
        assert [edge.kind for edge in chain] == ["call", "return", "local"]
        first, last = chain[0].source, chain[-1].target
        assert not isinstance(first, AccessPath) and non_ssa(first) is param_a
        assert not isinstance(last, AccessPath) and non_ssa(last) is a
        # paramB reaches f's parameter, but returns only to test2's call site
        assert graph.explain(a, param_b) is None


def test_definitions_of_a_variable(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(ISSUE_1742) as slither:
        contract = slither.get_contract_from_name("A")[0]
        graph = data_flow_graph(slither.compilation_units[0])
        a = contract.get_state_variable_from_name("a")
        definitions = graph.definitions(a)
        assert len(definitions) == 1
        assert isinstance(definitions[0], Assignment)
        assert definitions[0].node.function.name == "test1"
