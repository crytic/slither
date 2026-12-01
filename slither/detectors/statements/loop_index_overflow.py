"""
Module detecting loop indexes too narrow for the length of the array they iterate
"""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.solidity_types import ElementaryType
from slither.core.solidity_types.elementary_type import Uint
from slither.core.variables.local_variable import LocalVariable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.detectors.scope import Scope
from slither.slithir.operations import Binary, BinaryType, Length, TypeConversion
from slither.utils.output import Output

_BOUNDS = (BinaryType.LESS, BinaryType.LESS_EQUAL, BinaryType.GREATER, BinaryType.GREATER_EQUAL)


def _narrow_index(node: Node, value: object) -> LocalVariable | None:
    """The local a loop condition widens into value, if it is a narrow unsigned integer"""
    for ir in node.irs_of(TypeConversion):
        if ir.lvalue is not value or not isinstance(ir.variable, LocalVariable):
            continue
        index_type = ir.variable.type
        if (
            isinstance(index_type, ElementaryType)
            and index_type.type in Uint
            and index_type.size < 256
        ):
            return ir.variable
    return None


def _narrow_loop_conditions(function: Function) -> list[tuple[Node, LocalVariable]]:
    """The loop conditions comparing an index of a narrow type with an array length"""
    found: list[tuple[Node, LocalVariable]] = []
    for node in function.nodes:
        if node.type is not NodeType.IFLOOP:
            continue
        lengths = {ir.lvalue for ir in node.irs_of(Length)}
        for ir in node.irs_of(Binary):
            if ir.type not in _BOUNDS:
                continue
            left, right = ir.variable_left, ir.variable_right
            if right in lengths:
                index = _narrow_index(node, left)
            elif left in lengths:
                index = _narrow_index(node, right)
            else:
                continue
            if index is not None:
                found.append((node, index))
    return found


class LoopIndexOverflow(AbstractDetector):
    """
    Loop index narrower than the length it is compared with
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    # Opt-in: arrays are usually short in ways no analysis sees (the value-set analysis does
    # not bound lengths), see the gate numbers in Upgrading.md
    DEFAULT = False
    ARGUMENT = "loop-index-overflow"
    HELP = "Loop index of a type too narrow for the array length"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#loop-index-overflow"

    WIKI_TITLE = "Loop index overflow"
    WIKI_DESCRIPTION = (
        "Detects a loop whose condition compares an index of an unsigned type narrower than "
        "`uint256` with the length of an array (crytic/slither#1237). On an array longer than "
        "the type can count, the increment of the index overflows: the loop reverts under "
        "checked arithmetic and never ends in `unchecked` code or before 0.8. The detector is "
        "opt-in: run it with `--detect loop-index-overflow`."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Rewards {
    mapping(address => uint256) rewards;

    function update(address[] calldata users, uint256[] calldata amounts) external {
        for (uint8 i = 0; i < users.length; i++) {
            rewards[users[i]] += amounts[i];
        }
    }
}
```
With 256 users or more, `i++` overflows and `update` reverts."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Use `uint256` for loop indexes compared with an array length."

    def visit_function(self, function: Function) -> list[Output]:
        results: list[Output] = []
        for node, index in _narrow_loop_conditions(function):
            info: DETECTOR_INFO = [
                "The loop index ",
                index,
                f" ({index.type}) of ",
                function,
                " may overflow before reaching the array length:\n\t- ",
                node,
                "\n",
            ]
            results.append(self.generate_result(info))
        return results
