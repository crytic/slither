"""
Module detecting misuse of Boolean constants
"""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.core.solidity_types import ElementaryType
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import (
    Assignment,
    Call,
    Return,
    InitArray,
    Binary,
    BinaryType,
    Condition,
)
from slither.slithir.variables import Constant
from slither.utils.output import Output


class BooleanConstantMisuse(AbstractDetector):
    """
    Boolean constant misuse
    """

    SCOPE = Scope.FUNCTION_DECLARATIONS
    ARGUMENT = "boolean-cst"
    HELP = "Misuse of Boolean constant"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#misuse-of-a-boolean-constant"
    )

    WIKI_TITLE = "Misuse of a Boolean constant"
    WIKI_DESCRIPTION = """Detects the misuse of a Boolean constant."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract A {
	function f(uint x) public {
		// ...
        if (false) { // bad!
           // ...
        }
		// ...
	}

	function g(bool b) public returns (bool) {
		// ...
        return (b || true); // bad!
		// ...
	}
}
```
Boolean constants in code have only a few legitimate uses.
Other uses (in complex expressions, as conditionals) indicate either an error or, most likely, the persistence of faulty code."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """Verify and simplify the condition."""

    @staticmethod
    def _detect_boolean_constant_misuses(
        function: Function,
    ) -> set[Node]:
        """
        Detects and returns all nodes which misuse a Boolean constant.
        :param function: Function or modifier to detect assignment within.
        :return: The set of misusing nodes.
        """
        f_results: set[Node] = set()

        # Loop for every node in this function, looking for boolean constants
        for node in function.nodes:
            # Do not report "while(true)"
            if node.type == NodeType.IFLOOP and node.irs and len(node.irs) == 1:
                ir = node.irs[0]
                if isinstance(ir, Condition) and ir.value == Constant(
                    "True", ElementaryType("bool")
                ):
                    continue

            for ir in node.irs:
                if isinstance(ir, (Assignment, Call, Return, InitArray)):
                    # It's ok to use a bare boolean constant in these contexts
                    continue
                if isinstance(ir, Binary) and ir.type in [
                    BinaryType.ADDITION,
                    BinaryType.EQUAL,
                    BinaryType.NOT_EQUAL,
                ]:
                    # Comparing to a Boolean constant is dubious style, but harmless
                    # Equal is catch by another detector (informational severity)
                    continue
                for r in ir.read:
                    if isinstance(r, Constant) and isinstance(r.value, bool):
                        f_results.add(node)

        # Return the resulting set of nodes with improper uses of Boolean constants
        return f_results

    def visit_function(self, function: Function) -> list[Output]:
        """
        Detect Boolean constant misuses
        """
        results: list[Output] = []
        for node in self._detect_boolean_constant_misuses(function):
            info: DETECTOR_INFO = [
                function,
                " uses a Boolean constant improperly:\n\t-",
                node,
                "\n",
            ]

            res = self.generate_result(info)
            results.append(res)
        return results
