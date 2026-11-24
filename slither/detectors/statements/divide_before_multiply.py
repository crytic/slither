"""
Module detecting possible loss of precision due to divide before multiple
"""

from collections import defaultdict
from typing import TypeGuard

from slither.core.cfg.node import Node
from slither.core.declarations.contract import Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Binary, Assignment, BinaryType, LibraryCall, Operation
from slither.core.variables.variable import Variable
from slither.slithir.variables import Constant
from slither.utils.output import Output


def is_division(ir: Operation) -> TypeGuard[Binary | LibraryCall]:
    if isinstance(ir, Binary):
        if ir.type == BinaryType.DIVISION:
            return True

    if isinstance(ir, LibraryCall):
        if (
            ir.function is not None
            and ir.function.name is not None
            and ir.function.name.lower()
            in [
                "div",
                "safediv",
            ]
        ):
            if len(ir.arguments) == 2:
                if ir.lvalue:
                    return True
    return False


def is_multiplication(ir: Operation) -> TypeGuard[Binary | LibraryCall]:
    if isinstance(ir, Binary):
        if ir.type == BinaryType.MULTIPLICATION:
            return True

    if isinstance(ir, LibraryCall):
        if (
            ir.function is not None
            and ir.function.name is not None
            and ir.function.name.lower()
            in [
                "mul",
                "safemul",
            ]
        ):
            if len(ir.arguments) == 2:
                if ir.lvalue:
                    return True
    return False


def is_assert(node: Node) -> bool:
    if node.contains_require_or_assert():
        return True
    # Old Solidity code where using an internal 'assert(bool)' function
    # While we dont check that this function is correct, we assume it is
    # To avoid too many FP
    if "assert(bool)" in [
        ir.function.full_name for ir in node.internal_calls if ir.function is not None
    ]:
        return True
    return False


def _propagate_assignment(
    ir: Assignment, lvalue: Variable, node: Node, divisions: defaultdict[Variable, list[Node]]
) -> None:
    """Carry division taint across an assignment, or clear it when the lvalue is overwritten."""
    rvalue = ir.rvalue
    if isinstance(rvalue, Variable) and rvalue in divisions:
        # Avoid duplicate. We dont use set so we keep the order of the nodes
        if node not in divisions[rvalue]:
            divisions[lvalue] = divisions[rvalue] + [node]
        else:
            divisions[lvalue] = divisions[rvalue]
    else:
        # rvalue is not division-tainted, so the lvalue is being
        # fully overwritten. Clear any stale taint left over from
        # a previous division assignment to the same lvalue.
        divisions.pop(lvalue, None)


def _multiplied_division_nodes(
    ir: Binary | LibraryCall, node: Node, divisions: defaultdict[Variable, list[Node]]
) -> list[Node]:
    """Nodes involved in a multiplication whose operands are division results."""
    mul_arguments = ir.read if isinstance(ir, Binary) else ir.arguments
    nodes: list[Node] = []
    for r in mul_arguments:
        # Only variables can be division results
        if isinstance(r, Variable) and not isinstance(r, Constant) and (r in divisions):
            # Dont add node already present to avoid duplicate
            # We dont use set to keep the order of the nodes
            if node in divisions[r]:
                nodes += [n for n in divisions[r] if n not in nodes]
            else:
                nodes += [n for n in divisions[r] + [node] if n not in nodes]
    return nodes


def _explore_node(node: Node, divisions: defaultdict[Variable, list[Node]]) -> list[Node]:
    """Returns the nodes of the bug instance found in node, empty if none."""
    # List of nodes related to one bug instance
    node_results: list[Node] = []

    for ir in node.irs:
        # The lvalue of an assignment is always set
        if isinstance(ir, Assignment) and ir.lvalue is not None:
            _propagate_assignment(ir, ir.lvalue, node, divisions)

        # The lvalue of a division is always set (see is_division)
        if is_division(ir) and ir.lvalue is not None:
            divisions[ir.lvalue] = [node]

        if is_multiplication(ir):
            nodes = _multiplied_division_nodes(ir, node, divisions)
            if nodes:
                node_results = nodes

    if not node_results:
        return []
    equality_found = any(isinstance(ir, Binary) and ir.type == BinaryType.EQUAL for ir in node.irs)
    # We do not track the case where the multiplication is done in a require() or assert()
    # Which also contains a ==, to prevent FP due to the form
    # assert(a == b * c + a % b)
    if is_assert(node) and equality_found:
        return []
    return node_results


def _explore(
    to_explore: list[Node],
    f_results: list[list[Node]],
    divisions: defaultdict[Variable, list[Node]],
) -> None:
    explored = set()
    while to_explore:
        node = to_explore.pop()

        if node in explored:
            continue
        explored.add(node)

        node_results = _explore_node(node, divisions)
        if node_results:
            f_results.append(node_results)

        for son in node.sons:
            to_explore.append(son)


def detect_divide_before_multiply(
    contract: Contract,
) -> list[tuple[FunctionContract, list[Node]]]:
    """
    Detects and returns all nodes with multiplications of division results.
    :param contract: Contract to detect assignment within.
    :return: A list of nodes with multiplications of divisions.
    """

    # Create our result set.
    # List of tuple (function -> list(list(nodes)))
    # Each list(nodes) of the list is one bug instances
    # Each node in the list(nodes) is involved in the bug
    results: list[tuple[FunctionContract, list[Node]]] = []

    # Loop for each function and modifier.
    for function in contract.functions_declared + contract.modifiers_declared:
        if not function.entry_point:
            continue

        # List of list(nodes)
        # Each list(nodes) is one bug instances
        f_results: list[list[Node]] = []

        # lvalue -> node
        # track all the division results (and the assignment of the division results)
        divisions: defaultdict[Variable, list[Node]] = defaultdict(list)

        _explore([function.entry_point], f_results, divisions)

        for f_result in f_results:
            results.append((function, f_result))

    # Return the resulting set of nodes with divisions before multiplications
    return results


class DivideBeforeMultiply(AbstractDetector):
    """
    Divide before multiply
    """

    ARGUMENT = "divide-before-multiply"
    HELP = "Imprecise arithmetic operations order"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#divide-before-multiply"

    WIKI_TITLE = "Divide before multiply"
    WIKI_DESCRIPTION = """Solidity's integer division truncates. Thus, performing division before multiplication can lead to precision loss."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract A {
	function f(uint n) public {
        coins = (oldSupply / n) * interest;
    }
}
```
If `n` is greater than `oldSupply`, `coins` will be zero. For example, with `oldSupply = 5; n = 10, interest = 2`, coins will be zero.
If `(oldSupply * interest / n)` was used, `coins` would have been `1`.
In general, it's usually a good idea to re-arrange arithmetic to perform multiplication before division, unless the limit of a smaller type makes this dangerous."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """Consider ordering multiplication before division."""

    def _detect(self) -> list[Output]:
        """
        Detect divisions before multiplications
        """
        results = []
        for contract in self.contracts:
            divisions_before_multiplications = detect_divide_before_multiply(contract)
            if divisions_before_multiplications:
                for func, nodes in divisions_before_multiplications:
                    info: DETECTOR_INFO = [
                        func,
                        " performs a multiplication on the result of a division:\n",
                    ]

                    # sort the nodes to get deterministic results
                    nodes.sort(key=lambda x: x.node_id)

                    for node in nodes:
                        info += ["\t- ", node, "\n"]

                    res = self.generate_result(info)
                    results.append(res)

        return results
