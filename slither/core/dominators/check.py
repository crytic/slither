"""Dominators and dominance frontiers by their definitions, to check the fast algorithms.

`brute_force_dominators` removes each node in turn: d dominates n iff n is unreachable from the
roots once d is removed. Quadratic, for tests and checks of real CFGs.
"""

from slither.core.cfg.node import Node

Graph = dict[int, list[int]]


def reachable(roots: list[int], graph: Graph, removed: int | None = None) -> set[int]:
    seen = {root for root in roots if root != removed}
    worklist = list(seen)
    while worklist:
        for son in graph[worklist.pop()]:
            if son != removed and son not in seen:
                seen.add(son)
                worklist.append(son)
    return seen


def brute_force_dominators(roots: list[int], graph: Graph) -> dict[int, set[int]]:
    """The dominators of each node reachable from the roots."""
    found = reachable(roots, graph)
    dominators = {node: {node} for node in found}
    for candidate in found:
        without = reachable(roots, graph, candidate)
        for node in found - without:
            dominators[node].add(candidate)
    return dominators


def brute_force_frontier(dominators: dict[int, set[int]], graph: Graph) -> dict[int, set[int]]:
    """y is in DF(x) iff x dominates a predecessor of y and does not strictly dominate y"""
    frontier: dict[int, set[int]] = {node: set() for node in dominators}
    for pred in dominators:
        for node in graph[pred]:
            for x in dominators[pred]:
                if x == node or x not in dominators[node]:
                    frontier[x].add(node)
    return frontier


def node_graph(nodes: list[Node]) -> Graph:
    index = {node: i for i, node in enumerate(nodes)}
    return {index[node]: [index[son] for son in node.sons if son in index] for node in nodes}


def check_node_dominance(nodes: list[Node], entry: Node) -> list[str]:
    """Where the dominators, immediate dominators and frontiers of the CFG disagree with the
    definitions (empty when they agree)."""
    graph = node_graph(nodes)
    expected = brute_force_dominators([nodes.index(entry)], graph)
    frontier = brute_force_frontier(expected, graph)
    problems: list[str] = []
    for i, node in enumerate(nodes):
        if i not in expected:
            if node.dominators != {node} or node.immediate_dominator is not None:
                problems.append(f"unreachable node {node.node_id} has dominators")
            continue
        if {nodes.index(d) for d in node.dominators if d in nodes} != expected[i]:
            problems.append(f"dominators of node {node.node_id}")
        if {nodes.index(d) for d in node.dominance_frontier if d in nodes} != frontier[i]:
            problems.append(f"dominance frontier of node {node.node_id}")
        idom = node.immediate_dominator
        if idom is not None and node not in idom.dominator_successors:
            problems.append(f"node {node.node_id} is not a successor of its immediate dominator")
    return problems
