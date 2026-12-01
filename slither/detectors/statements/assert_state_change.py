"""
Module detecting state changes in assert calls
"""

from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations.internal_call import InternalCall
from slither.utils.output import Output


def detect_assert_state_change(
    function: Function,
) -> list[tuple[Function, Node]]:
    """
    Detects and returns all nodes with assert calls that change contract state from within the invariant
    :param function: Function or modifier to detect
    :return: A list of nodes with assert calls that change contract state from within the invariant
    """

    # Create our result set.
    # List of tuples (function, node)
    results = []

    for ir_call in function.solidity_calls:
        # Detect assert() calls
        if ir_call.function.name == "assert(bool)" and (
            # Detect direct changes to state
            ir_call.node.state_variables_written
            or
            # Detect changes to state via function calls
            any(
                callee.all_state_variables_written()
                for call in function.calls_at(ir_call.node)
                if isinstance(call.operation, InternalCall)
                and (callee := call.inline_callee) is not None
            )
        ):
            results.append((function, ir_call.node))

    # Return the resulting set of nodes
    return results


class AssertStateChange(AbstractDetector):
    """
    Assert state change
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    ARGUMENT = "assert-state-change"
    HELP = "Assert state change"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#assert-state-change"
    WIKI_TITLE = "Assert state change"
    WIKI_DESCRIPTION = """Incorrect use of `assert()`. See Solidity best [practices](https://solidity.readthedocs.io/en/latest/control-structures.html#id4)."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract A {

  uint s_a;

  function bad() public {
    assert((s_a += 1) > 10);
  }
}
```
The assert in `bad()` increments the state variable `s_a` while checking for the condition.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """Use `require` for invariants modifying the state."""

    def visit_function(self, function: Function) -> list[Output]:
        """
        Detect assert calls that change state from within the invariant
        """
        results: list[Output] = []
        assert_state_change = detect_assert_state_change(function)
        for func, node in assert_state_change:
            info: DETECTOR_INFO = [
                func,
                " has an assert() call which possibly changes state.\n",
            ]
            info += ["\t-", node, "\n"]
            info += ["Consider using require() or change the invariant to not modify the state.\n"]
            res = self.generate_result(info)
            results.append(res)
        return results
