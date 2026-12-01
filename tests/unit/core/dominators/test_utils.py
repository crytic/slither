"""Dominators and dominance frontiers against their definitions"""

import random

import pytest

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.dominators.check import (
    Graph,
    brute_force_dominators as _brute_dominators,
    brute_force_frontier as _brute_frontier,
    check_node_dominance,
)
from slither.core.dominators.utils import compute_dominance


def _check(roots: list[int], graph: Graph) -> None:
    dominance = compute_dominance(roots, graph.__getitem__)
    expected = _brute_dominators(roots, graph)
    assert set(dominance.order) == set(expected)
    for node, dominators in expected.items():
        chain: set[int] = set()
        current: int | None = node
        while current is not None:
            chain.add(current)
            current = dominance.idom[current]
        assert chain == dominators, node
    assert dominance.frontier == _brute_frontier(expected, graph)


def _random_graph(rng: random.Random) -> Graph:
    size = rng.randint(1, 25)
    density = rng.random() * 0.25
    graph: Graph = {node: [] for node in range(size)}
    for node in range(size):
        for son in range(size):
            if rng.random() < density:
                graph[node].append(son)
        if rng.random() < 0.1 and graph[node]:
            graph[node].append(graph[node][0])
    return graph


@pytest.mark.parametrize("seed", range(300))
def test_random_graphs_match_the_definition(seed: int) -> None:
    rng = random.Random(seed)
    graph = _random_graph(rng)
    roots = [0]
    if rng.random() < 0.3:
        roots.append(rng.randrange(len(graph)))
    _check(roots, graph)


CLASSIC: dict[str, tuple[list[int], Graph]] = {
    # Two entries into a loop: neither header dominates the other
    "irreducible": ([0], {0: [1, 2], 1: [2], 2: [1, 3], 3: []}),
    # 0 -> 2 is critical: 0 has two successors and 2 two predecessors
    "critical-edge": ([0], {0: [1, 2], 1: [2], 2: []}),
    # Both successors of the condition are the join (if without body nor else)
    "repeated-edge": ([0], {0: [1, 1], 1: []}),
    # Loop whose header is its own frontier, with a break and a continue
    "loop-break-continue": (
        [0],
        {0: [1], 1: [2, 5], 2: [3, 4], 3: [1], 4: [5], 5: []},
    ),
    "self-loop": ([0], {0: [0, 1], 1: [1]}),
    # Unreachable cycle hung on its own root
    "dead-cycle": ([0, 2], {0: [1], 1: [], 2: [3], 3: [2, 1]}),
}


@pytest.mark.parametrize("name", sorted(CLASSIC))
def test_classic_shapes_match_the_definition(name: str) -> None:
    roots, graph = CLASSIC[name]
    _check(roots, graph)


def test_repeated_edge_is_not_a_join() -> None:
    dominance = compute_dominance([0], {0: [1, 1], 1: []}.__getitem__)
    assert dominance.idom[1] == 0
    assert dominance.frontier == {0: set(), 1: set()}


SOURCE = """
contract C {
    uint s;
    function empty_if(bool c) external returns (uint x) {
        if (c) {}
        if (c) {} else { x = 1; }
        if (c) { x = 2; }
    }
    function loops(uint n) external returns (uint r) {
        for (uint i; i < n; i++) {
            if (i == 3) continue;
            if (i == 7) break;
            while (r < i) { r++; if (r == 5) return r; }
        }
        do { r--; } while (r > 10);
    }
    function asm(uint n) external returns (uint r) {
        assembly {
            for { let i := 0 } lt(i, n) { i := add(i, 1) } {
                if eq(i, 3) { continue }
                if eq(i, 5) { break }
                r := add(r, i)
            }
            function g(x) -> y {
                for {} 1 {} { if eq(x, 1) { leave } y := add(y, 1) if gt(y, x) { break } }
                y := 7
            }
            switch n case 0 { r := 1 } case 1 { r := g(n) } default { r := 2 }
        }
    }
    function tried(address a) external returns (uint r) {
        try C(a).loops(1) returns (uint v) { r = v; } catch Error(string memory) { r = 1; }
        catch { r = 2; }
        unchecked { r += 1; }
    }
    modifier twice() { _; if (s == 0) { _; } }
    function guarded() external twice { s += 1; }
}
"""


def test_solidity_cfgs_match_the_definition(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.26") as slither:
        functions = slither.get_contract_from_name("C")[0].functions_and_modifiers_declared
        for function in functions:
            nodes = list(function.nodes)
            assert check_node_dominance(nodes, function.entry_point) == []


def test_empty_if_does_not_put_the_end_if_in_the_frontier_of_the_condition(
    slither_from_solidity_source,
) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.26") as slither:
        function = slither.get_contract_from_name("C")[0].get_function_from_signature(
            "empty_if(bool)"
        )
        conditions = [node for node in function.nodes if node.type is NodeType.IF]
        empty = conditions[0]
        assert empty.sons[0] is empty.sons[1]
        assert empty.sons[0].immediate_dominator is empty
        assert empty.dominance_frontier == set()
