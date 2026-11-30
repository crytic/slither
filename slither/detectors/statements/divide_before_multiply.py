"""
Module detecting possible loss of precision due to divide before multiple
"""

from typing import TypeGuard

from slither.core.cfg.node import Node
from slither.core.declarations.contract import Contract
from slither.core.declarations import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Binary, Assignment, BinaryType, LibraryCall, Operation
from slither.core.variables.variable import Variable
from slither.slithir.operations.ssa_result import ResultKind, SSAResult
from slither.slithir.utils.ssa_form import BlockParameter
from slither.slithir.variables import Constant
from slither.utils.output import Output


def is_division(ir: Operation) -> TypeGuard[Binary | LibraryCall]:
    if isinstance(ir, Binary):
        if ir.type == BinaryType.DIVISION:
            return True

    if isinstance(ir, LibraryCall):
        called = ir.function
        if called is not None and called.name.lower() in [
            "div",
            "safediv",
        ]:
            if len(ir.arguments) == 2:
                if ir.lvalue:
                    return True
    return False


def is_multiplication(ir: Operation) -> TypeGuard[Binary | LibraryCall]:
    if isinstance(ir, Binary):
        if ir.type == BinaryType.MULTIPLICATION:
            return True

    if isinstance(ir, LibraryCall):
        called = ir.function
        if called is not None and called.name.lower() in [
            "mul",
            "safemul",
        ]:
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
        ir.function.full_name
        for ir in [*node.internal_calls, *node.solidity_calls]
        if ir.function is not None
    ]:
        return True
    return False


def _division_chain(function: Function, value: object, seen: set[object]) -> list[Node] | None:
    """The nodes carrying a division result to value: the division, then the copies, in
    order; None if value may not be one. Merges and the calls that may change a state
    variable keep the values reaching them."""
    if value in seen or not isinstance(value, Variable) or isinstance(value, Constant):
        return None
    seen.add(value)
    step = function.ssa_definition(value)
    if isinstance(step, BlockParameter):
        if step.is_entry:
            return None
        chains = (_division_chain(function, incoming, seen) for incoming in step.read)
        return next((chain for chain in chains if chain is not None), None)
    if isinstance(step, SSAResult):
        if step.kind is not ResultKind.STATE:
            return None
        return _division_chain(function, step.previous, seen)
    if step is None:
        return None
    if is_division(step):
        return [step.node]
    if isinstance(step, Assignment):
        chain = _division_chain(function, step.rvalue, seen)
        if chain is None:
            return None
        return chain if step.node in chain else [*chain, step.node]
    return None


def _explore_node(function: Function, node: Node) -> list[Node]:
    """The nodes of the bug instance found in node, empty if none: the division nodes, the
    copies of their results and the multiplication."""
    node_results: list[Node] = []
    for ir in node.irs_ssa:
        if not is_multiplication(ir):
            continue
        operands = ir.read if isinstance(ir, Binary) else ir.arguments
        nodes: list[Node] = []
        for operand in operands:
            chain = _division_chain(function, operand, set())
            if chain is not None:
                nodes += [n for n in dict.fromkeys([*chain, node]) if n not in nodes]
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

        for node in sorted(function.nodes, key=lambda n: n.node_id):
            node_results = _explore_node(function, node)
            if node_results:
                results.append((function, node_results))

    # Return the resulting set of nodes with divisions before multiplications
    return results


class DivideBeforeMultiply(AbstractDetector):
    """
    Divide before multiply
    """

    SCOPE = Scope.CONTRACTS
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

    def visit_contract(self, contract: Contract) -> list[Output]:
        """
        Detect divisions before multiplications
        """
        results: list[Output] = []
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
