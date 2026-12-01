"""
Module detecting arithmetic computed in a narrow integer type and then widened
"""

from slither.analyses.dataflow.value_analysis import VALUE_ANALYSIS, ValueDriver, value_analysis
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


def _fits(driver: ValueDriver, function: Function, binary: Binary, size: int) -> bool:
    """Whether the value analysis proves the unsigned result of binary within size bits"""
    node = binary.node
    computed = node.irs_of(Binary)
    computed_ssa = node.irs_ssa_of(Binary)
    if len(computed) != len(computed_ssa) or str(binary.lvalue.type).startswith("int"):
        return False
    ssa = computed_ssa[computed.index(binary)]
    bounds: list[int] = []
    for operand in (ssa.variable_left, ssa.variable_right):
        value = driver.value_before(function, node, ssa, operand)
        if value is None or value.high is None:
            return False
        bounds.append(value.high)
    left, right = bounds
    if binary.type is BinaryType.ADDITION:
        largest = left + right
    elif binary.type is BinaryType.MULTIPLICATION:
        largest = left * right
    elif binary.type is BinaryType.LEFT_SHIFT and right < 256:
        largest = left << right
    elif binary.type is BinaryType.POWER and right < 256 and left < 2**64:
        largest = int(left**right)
    else:
        return False
    return largest < 2**size


def _widened_arithmetic(driver: ValueDriver, function: Function) -> list[Node]:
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
            if (
                narrow is not None
                and wide is not None
                and narrow < wide
                and node not in found
                and not _fits(driver, function, binary, narrow)
            ):
                found.append(node)
    return found


class ArithmeticBeforeWidening(AbstractDetector):
    """
    Arithmetic in a narrow type converted to a wider one
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    ANALYSES = (VALUE_ANALYSIS,)
    # Opt-in: the operands are usually bounded by design in ways the value analysis does not
    # see (timestamps plus delays, basis points), see the gate numbers in Upgrading.md
    DEFAULT = False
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
        "although the wider type the result is stored in could hold it. An operation whose "
        "result the value-set analysis bounds within the narrow type is not reported. The "
        "detector is opt-in: run it with `--detect arithmetic-before-widening`."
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
        driver = value_analysis(self.compilation_unit)
        for node in _widened_arithmetic(driver, function):
            info: DETECTOR_INFO = [
                function,
                " computes arithmetic in a narrow type before widening it:\n\t- ",
                node,
                "\n",
            ]
            results.append(self.generate_result(info))
        return results
