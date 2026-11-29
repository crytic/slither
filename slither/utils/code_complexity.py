# Function computing the code complexity
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from slither.core.declarations import Function
    from slither.core.cfg.node import Node


def compute_number_edges(function: "Function") -> int:
    """
    Compute the number of edges of the CFG
    Args:
        function (core.declarations.function.Function)
    Returns:
        int
    """
    n = 0
    for node in function.nodes:
        n += len(node.sons)
    return n


def compute_strongly_connected_components(function: "Function") -> list[list["Node"]]:
    """
        Compute strongly connected components
        Based on Kosaraju algo
        Implem follows wikipedia algo: https://en.wikipedia.org/wiki/Kosaraju%27s_algorithm#The_algorithm
    Args:
        function (core.declarations.function.Function)
    Returns:
        list(list(nodes))
    """
    visited = dict.fromkeys(function.nodes, False)
    assigned = dict.fromkeys(function.nodes, False)
    components = []
    l = []

    def visit(node: "Node") -> None:
        if not visited[node]:
            visited[node] = True
            for son in node.sons:
                visit(son)
            l.append(node)

    for n in function.nodes:
        visit(n)

    def assign(node: "Node", root: list["Node"]) -> None:
        if not assigned[node]:
            assigned[node] = True
            root.append(node)
            for father in node.fathers:
                assign(father, root)

    for n in reversed(l):
        component: list[Node] = []
        assign(n, component)
        if component:
            components.append(component)

    return components


def compute_cyclomatic_complexity(function: "Function") -> int:
    """
    Compute the cyclomatic complexity of a function
    Args:
        function (core.declarations.function.Function)
    Returns:
        int
    """
    # from https://en.wikipedia.org/wiki/Cyclomatic_complexity
    # M = E - N + 2P
    # where M is the complexity
    # E number of edges
    # N number of nodes
    # P number of connected components (always 1 for a function)

    # The nodes lowered from the control flow inside a statement's expression count as that
    # statement: the decisions are those of the source-level control flow
    groups = set()
    E = 0
    N = 0
    for node in function.nodes:
        group = node.expression_control_flow
        if group is None:
            E += len(node.sons)
            N += 1
        elif group not in groups:
            groups.add(group)
            E += group.sons(function.nodes) + group.decisions
            N += 1
    P = 1
    return E - N + 2 * P
