"""
Module detecting misuse of Boolean constants
"""

from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.core.declarations.contract import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import (
    Binary,
    BinaryType,
)
from slither.slithir.variables import Constant
from slither.utils.output import Output


class BooleanEquality(AbstractDetector):
    """
    Boolean constant equality
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "boolean-equal"
    HELP = "Comparison to boolean constant"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#boolean-equality"

    WIKI_TITLE = "Boolean equality"
    WIKI_DESCRIPTION = """Detects the comparison to boolean constants."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract A {
	function f(bool x) public {
		// ...
        if (x == true) { // bad!
           // ...
        }
		// ...
	}
}
```
Boolean constants can be used directly and do not need to be compare to `true` or `false`."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """Remove the equality to the boolean constant."""

    @staticmethod
    def _detect_boolean_equality(
        contract: Contract,
    ) -> list[tuple[Function, set[Node]]]:
        # Create our result set.
        results: list[tuple[Function, set[Node]]] = []

        # Loop for each function and modifier.

        for function in contract.functions_and_modifiers_declared:
            f_results = set()

            # Loop for every node in this function, looking for boolean constants
            for node in function.nodes:
                for ir in node.irs:
                    if isinstance(ir, Binary):
                        if ir.type in [BinaryType.EQUAL, BinaryType.NOT_EQUAL]:
                            for r in ir.read:
                                if isinstance(r, Constant):
                                    if isinstance(r.value, bool):
                                        f_results.add(node)
                results.append((function, f_results))

        # Return the resulting set of nodes with improper uses of Boolean constants
        return results

    def visit_contract(self, contract: Contract) -> list[Output]:
        """
        Detect Boolean constant misuses
        """
        results: list[Output] = []
        boolean_constant_misuses = self._detect_boolean_equality(contract)
        for func, nodes in boolean_constant_misuses:
            for node in nodes:
                info: DETECTOR_INFO = [
                    func,
                    " compares to a boolean constant:\n\t-",
                    node,
                    "\n",
                ]

                res = self.generate_result(info)
                results.append(res)
        return results
