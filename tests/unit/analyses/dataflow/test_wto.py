"""Weak topological ordering (Bourdoncle) over Slither CFGs."""

from slither.analyses.dataflow.graph import Direction, function_graph
from slither.analyses.dataflow.wto import Component, build_wto, flatten, heads
from slither.core.cfg.node import NodeType

LOOPS = """
contract L {
    function loops(uint n) public pure returns (uint s) {
        for (uint i = 0; i < n; i++) {
            for (uint j = 0; j < i; j++) {
                s += j;
            }
        }
        while (s > 10) {
            s -= 3;
        }
    }
}
"""


def _components(elements) -> list[Component]:
    found = []
    pending = list(elements)
    while pending:
        element = pending.pop()
        if isinstance(element, Component):
            found.append(element)
            pending.extend(element.body)
    return found


def test_wto_of_nested_loops(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(LOOPS) as slither:
        function = slither.get_contract_from_name("L")[0].get_function_from_signature(
            "loops(uint256)"
        )
        graph = function_graph(function)
        order = build_wto(graph.roots, lambda n: graph.successors[n])
        components = _components(order)
        assert len(components) == 3
        assert all(c.head.type is NodeType.IFLOOP for c in components)
        nested = [c for c in components if any(isinstance(e, Component) for e in c.body)]
        assert len(nested) == 1
        flat = flatten(order)
        assert sorted(n.node_id for n in flat) == sorted(n.node_id for n in graph.nodes)
        position = {node: index for index, node in enumerate(flat)}
        loop_heads = heads(order)
        for node in graph.nodes:
            for succ in graph.successors[node]:
                # every edge goes forward in the ordering, except back edges to loop heads
                assert position[node] < position[succ] or succ in loop_heads


def test_backward_graph_roots_are_exits(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(LOOPS) as slither:
        function = slither.get_contract_from_name("L")[0].get_function_from_signature(
            "loops(uint256)"
        )
        backward = function_graph(function, Direction.BACKWARD)
        forward = function_graph(function)
        assert set(backward.roots) == {n for n in forward.nodes if not forward.successors[n]}
        for node in forward.nodes:
            for succ in forward.successors[node]:
                assert node in backward.successors[succ]
