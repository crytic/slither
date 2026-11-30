from slither.core.declarations import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Binary, BinaryType
from slither.slithir.variables import Constant
from slither.core.declarations.function_contract import FunctionContract
from slither.utils.output import Output
from slither.slithir.operations.operation import Operation


def _is_bit_count(value: Constant) -> bool:
    """A constant that reads as a number of bits: a multiple of 8 up to 256."""
    count = value.value
    return isinstance(count, int) and 0 < count <= 256 and count % 8 == 0


def _is_swapped_shift(ir: Operation) -> bool:
    """`shl(x, 8)` / `shr(x, 8)`: a bit count shifted by a variable amount.

    The IR places the shifted value on the left. A constant there that is not a bit count
    (`shl(n, 1)`, masks, lookup tables) is a deliberate operand, not a mixup.
    """
    if not isinstance(ir, Binary):
        return False
    if ir.type not in (BinaryType.LEFT_SHIFT, BinaryType.RIGHT_SHIFT):
        return False
    left = ir.variable_left
    return (
        isinstance(left, Constant)
        and _is_bit_count(left)
        and not isinstance(ir.variable_right, Constant)
    )


class ShiftParameterMixup(AbstractDetector):
    """
    Detect inline-assembly shifts whose value and shift amount are swapped
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "incorrect-shift"
    HELP = "The order of parameters in a shift instruction is incorrect."
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#incorrect-shift-in-assembly"
    )

    WIKI_TITLE = "Incorrect shift in assembly."
    WIKI_DESCRIPTION = (
        "Detect if the values in an inline-assembly shift are reversed: a bit count "
        "(a multiple of 8 up to 256) is shifted by a variable amount. Constants that are "
        "shifted on purpose (`shl(n, 1)`, masks, lookup tables) are not reported."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C {
    function f() internal returns (uint a) {
        assembly {
            a := shr(a, 8)
        }
    }
}
```
The shift statement will right-shift the constant 8 by `a` bits"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Swap the order of parameters."

    def _check_function(self, f: FunctionContract) -> list[Output]:
        results = []
        for node in f.nodes:
            if not node.is_yul:
                continue
            if any(_is_swapped_shift(ir) for ir in node.irs):
                info: DETECTOR_INFO = [
                    f,
                    " contains an incorrect shift operation: ",
                    node,
                    "\n",
                ]
                results.append(self.generate_result(info))
        return results

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        for f in contract.functions:
            if f.contract_declarer != contract:
                continue

            if f.contains_assembly:
                results += self._check_function(f)
        return results
