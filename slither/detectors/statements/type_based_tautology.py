"""
Module detecting tautologies and contradictions based on types in comparison operations over integers
"""

from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.core.declarations.contract import Contract
from slither.core.solidity_types.elementary_type import Int, Uint
from slither.core.variables.variable import Variable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Binary, BinaryType
from slither.slithir.utils.implicit_conversion import value_before_widening
from slither.slithir.variables import Constant
from slither.utils.output import Output


def typeRange(t: str) -> tuple[int, int]:
    bits = int(t.split("int")[1])
    if t in Uint:
        return 0, (1 << bits) - 1
    assert t in Int
    half = 1 << (bits - 1)
    return -half, half - 1


def _detect_tautology_or_contradiction(low: int, high: int, cval: int, op: BinaryType) -> bool:
    """
    Return true if "[low high] op cval " is always true or always false
    :param low:
    :param high:
    :param cval:
    :param op:
    :return:
    """
    if op is BinaryType.LESS:
        # a < cval
        # its a tautology if
        # high(a) < cval
        # its a contradiction if
        # low(a) >= cval
        return high < cval or low >= cval
    if op is BinaryType.GREATER:
        # a > cval
        # its a tautology if
        # low(a) > cval
        # its a contradiction if
        # high(a) <= cval
        return low > cval or high <= cval
    if op is BinaryType.LESS_EQUAL:
        # a <= cval
        # its a tautology if
        # high(a) <= cval
        # its a contradiction if
        # low(a) > cval
        return (high <= cval) or (low > cval)
    if op is BinaryType.GREATER_EQUAL:
        # a >= cval
        # its a tautology if
        # low(a) >= cval
        # its a contradiction if
        # high(a) < cval
        return (low >= cval) or (high < cval)
    if op in (BinaryType.EQUAL, BinaryType.NOT_EQUAL):
        # a == cval is a contradiction, and a != cval a tautology, if cval is out of [low high]
        return cval < low or cval > high
    return False


def _constant_comparison_decided(constant: Constant, operand: object, op: BinaryType) -> bool:
    """True if "operand op constant" has the same result for every value of operand's type"""
    value = constant.value
    operand_type = str(operand.type if isinstance(operand, Variable) else None)
    if operand_type not in Int + Uint or not isinstance(value, int):
        return False
    low, high = typeRange(operand_type)
    return _detect_tautology_or_contradiction(low, high, value, op)


class TypeBasedTautology(AbstractDetector):
    """
    Type-based tautology or contradiction
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "tautology"
    HELP = "Tautology or contradiction"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#tautology-or-contradiction"
    )

    WIKI_TITLE = "Tautology or contradiction"
    WIKI_DESCRIPTION = """Detects expressions that are tautologies or contradictions."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract A {
	function f(uint x) public {
		// ...
        if (x >= 0) { // bad -- always true
           // ...
        }
		// ...
	}

	function g(uint8 y) public returns (bool) {
		// ...
        return (y < 512); // bad!
		// ...
	}
}
```
`x` is a `uint256`, so `x >= 0` will be always true.
`y` is a `uint8`, so `y <512` will be always true.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        """Fix the incorrect comparison by changing the value type or the comparison."""
    )

    flip_table = {
        BinaryType.GREATER: BinaryType.LESS,
        BinaryType.GREATER_EQUAL: BinaryType.LESS_EQUAL,
        BinaryType.LESS: BinaryType.GREATER,
        BinaryType.LESS_EQUAL: BinaryType.GREATER_EQUAL,
        BinaryType.EQUAL: BinaryType.EQUAL,
        BinaryType.NOT_EQUAL: BinaryType.NOT_EQUAL,
    }

    def _is_tautology(self, ir: Binary, node: Node) -> bool:
        """True if ir compares an integer with a constant outside or bounding its type range"""
        if ir.type not in self.flip_table:
            return False
        # Reason on the range of the operand before solc widened it to the common type of
        # the comparison
        left = value_before_widening(ir.variable_left, node)
        right = value_before_widening(ir.variable_right, node)
        if isinstance(ir.variable_left, Constant) and _constant_comparison_decided(
            ir.variable_left, right, self.flip_table[ir.type]
        ):
            return True
        return isinstance(ir.variable_right, Constant) and _constant_comparison_decided(
            ir.variable_right, left, ir.type
        )

    def detect_type_based_tautologies(self, contract: Contract) -> list[tuple[Function, set[Node]]]:
        """
        Detects and returns all nodes with tautology/contradiction comparisons (based on type alone).
        :param contract: Contract to detect assignment within.
        :return: A list of nodes with tautolgies/contradictions.
        """

        results: list[tuple[Function, set[Node]]] = []
        for function in contract.functions_declared:
            f_results = {
                node
                for node in function.nodes
                for ir in node.irs_of(Binary)
                if self._is_tautology(ir, node)
            }
            results.append((function, f_results))

        # Return the resulting set of nodes with tautologies and contradictions
        return results

    def visit_contract(self, contract: Contract) -> list[Output]:
        """
        Detect tautological (or contradictory) comparisons
        """
        results: list[Output] = []
        tautologies = self.detect_type_based_tautologies(contract)
        if tautologies:
            for func, nodes in tautologies:
                for node in nodes:
                    info: DETECTOR_INFO = [func, " contains a tautology or contradiction:\n"]
                    info += ["\t- ", node, "\n"]

                    res = self.generate_result(info)
                    results.append(res)
        return results
