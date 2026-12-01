"""
Module detecting arithmetic computed in a narrow integer type and then widened
"""

from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.core.solidity_types import ElementaryType
from slither.core.solidity_types.elementary_type import Int, Uint
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.detectors.scope import Scope
from slither.slithir.operations import Binary, BinaryType, TypeConversion
from slither.slithir.variables import Constant, TemporaryVariable
from slither.utils.output import Output

# The operations whose result can exceed the range of their operands' type
_GROWING = (
    BinaryType.ADDITION,
    BinaryType.MULTIPLICATION,
    BinaryType.POWER,
    BinaryType.LEFT_SHIFT,
)


def _integer_size(t: object) -> int | None:
    if isinstance(t, ElementaryType) and t.type in Int + Uint:
        return t.size
    return None


def _is_constant(value: object, conversions: dict[object, TypeConversion]) -> bool:
    """A constant, or the conversion of one (`uint8(2)`)"""
    conversion = conversions.get(value)
    if conversion is not None:
        value = conversion.variable
    return isinstance(value, Constant)


def _widened_arithmetic(function: Function) -> list[Node]:
    """The nodes converting to a wider integer type the result of an arithmetic operation
    computed in the narrower type of its operands"""
    computed: dict[TemporaryVariable, Binary] = {
        ir.lvalue: ir
        for node in function.nodes
        for ir in node.irs_of(Binary)
        if ir.type in _GROWING and isinstance(ir.lvalue, TemporaryVariable)
    }
    conversions: dict[object, TypeConversion] = {
        ir.lvalue: ir for node in function.nodes for ir in node.irs_of(TypeConversion)
    }
    found: list[Node] = []
    for node in function.nodes:
        for ir in node.irs_of(TypeConversion):
            binary = (
                computed.get(ir.variable) if isinstance(ir.variable, TemporaryVariable) else None
            )
            if binary is None:
                continue
            operands = (binary.variable_left, binary.variable_right)
            if all(_is_constant(v, conversions) for v in operands):
                continue
            narrow = _integer_size(binary.lvalue.type)
            wide = _integer_size(ir.type)
            if narrow is not None and wide is not None and narrow < wide and node not in found:
                found.append(node)
    return found


class ArithmeticBeforeWidening(AbstractDetector):
    """
    Arithmetic in a narrow type converted to a wider one
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    ARGUMENT = "arithmetic-before-widening"
    HELP = "Arithmetic computed in a narrow type, then widened"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#arithmetic-before-widening"
    )

    WIKI_TITLE = "Arithmetic before widening"
    WIKI_DESCRIPTION = (
        "Detects an addition, multiplication, exponentiation or left shift computed in the "
        "integer type of its operands whose result is then converted, implicitly or explicitly, "
        "to a wider integer type (crytic/slither#2273). The operation overflows in the narrow "
        "type (a revert under checked arithmetic, a silent wrap in `unchecked` or before 0.8), "
        "although the wider type the result is stored in could hold it."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Rewards {
    uint64 rate;
    uint64 duration;

    function total() external view returns (uint256) {
        return rate * duration;
    }
}
```
`rate * duration` is computed in `uint64` and only then converted to `uint256`: `total` reverts once
the product exceeds `2^64 - 1`, although its `uint256` result could hold it."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Convert an operand to the wider type before the operation: `uint256(rate) * duration`."
    )

    def visit_function(self, function: Function) -> list[Output]:
        results: list[Output] = []
        for node in _widened_arithmetic(function):
            info: DETECTOR_INFO = [
                function,
                " computes arithmetic in a narrow type before widening it:\n\t- ",
                node,
                "\n",
            ]
            results.append(self.generate_result(info))
        return results
