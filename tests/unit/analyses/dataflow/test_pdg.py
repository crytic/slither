"""Control dependence from post-dominance."""

from slither.analyses.dataflow.pdg import control_dependence
from slither.core.cfg.node import NodeType

SOURCE = """
contract C {
    uint256 total;
    function early(uint256 x) external returns (uint256) {
        if (x == 0) { return 1; }
        total = x;
        return 2;
    }
    function loop(uint256 n) external {
        for (uint256 i = 0; i < n; i++) { total += i; }
        total = 0;
    }
}
"""


def _dependences(function) -> set[tuple[str, str]]:
    def label(node) -> str:
        return node.type.value if node.expression is None else str(node.expression)

    return {
        (label(decider), label(node))
        for node, deciders in control_dependence(function).items()
        for decider in deciders
    }


def test_statements_after_an_early_return_depend_on_its_condition(
    slither_from_solidity_source,
) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        early = slither.get_contract_from_name("C")[0].get_function_from_signature("early(uint256)")
        found = _dependences(early)
        assert ("x == 0", "1") in found
        assert ("x == 0", "total = x") in found
        assert ("x == 0", "2") in found
        entry = early.entry_point
        assert entry is not None and control_dependence(early)[entry] == []


def test_loop_body_depends_on_the_loop_condition(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        loop = slither.get_contract_from_name("C")[0].get_function_from_signature("loop(uint256)")
        found = _dependences(loop)
        assert ("i < n", "total += i") in found
        assert ("i < n", "i ++") in found
        # The condition decides whether it runs again
        assert ("i < n", "i < n") in found
        assert not any(target == "total = 0" for _, target in found)
        assert all(
            node.type is not NodeType.IFLOOP or deciders == [node]
            for node, deciders in control_dependence(loop).items()
        )
