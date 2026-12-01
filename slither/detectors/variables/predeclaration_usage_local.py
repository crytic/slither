"""
Module detecting any path leading to usage of a local variable before it is declared.
"""

from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.core.declarations.contract import Contract
from slither.core.variables.local_variable import LocalVariable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    ALL_SOLC_VERSIONS_04,
    DETECTOR_INFO,
)
from slither.utils.output import Output


class PredeclarationUsageLocal(AbstractDetector):
    """
    Pre-declaration usage of local variable
    """

    ARGUMENT = "variable-scope"
    HELP = "Local variables used prior their declaration"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#pre-declaration-usage-of-local-variables"

    WIKI_TITLE = "Pre-declaration usage of local variables"
    WIKI_DESCRIPTION = "Detects the possible usage of a variable before the declaration is stepped over (either because it is later declared, or declared in another scope)."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C {
    function f(uint z) public returns (uint) {
        uint y = x + 9 + z; // 'x' is used pre-declaration
        uint x = 7;

        if (z % 2 == 0) {
            uint max = 5;
            // ...
        }

        // 'max' was intended to be 5, but it was mistakenly declared in a scope and not assigned (so it is zero).
        for (uint i = 0; i < max; i++) {
            x += 1;
        }

        return x;
    }
}
```
In the case above, the variable `x` is used before its declaration, which may result in unintended consequences.
Additionally, the for-loop uses the variable `max`, which is declared in a previous scope that may not always be reached. This could lead to unintended consequences if the user mistakenly uses a variable prior to any intended declaration assignment. It also may indicate that the user intended to reference a different variable."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Move all variable declarations prior to any usage of the variable, and ensure that reaching a variable declaration does not depend on some conditional if it is used unconditionally."

    VULNERABLE_SOLC_VERSIONS = ALL_SOLC_VERSIONS_04

    @staticmethod
    def detect_predeclared_local_usage(function: Function) -> list[tuple[Node, LocalVariable]]:
        """
        The nodes of function using a local variable that some path from the entry reaches
        without passing its declaration: the declaration does not dominate the use.
        """
        declarations: dict[LocalVariable, list[Node]] = {}
        for node in function.nodes:
            if node.variable_declaration is not None:
                declarations.setdefault(node.variable_declaration, []).append(node)
        declared = set(function.parameters + function.returns)
        results: list[tuple[Node, LocalVariable]] = []
        for node in function.nodes:
            for variable in dict.fromkeys(node.local_variables_read + node.local_variables_written):
                if variable in declared:
                    continue
                if not any(d in node.dominators for d in declarations.get(variable, [])):
                    results.append((node, variable))
        return results

    def detect_predeclared_in_contract(
        self, contract: Contract
    ) -> list[tuple[Function, list[tuple[Node, LocalVariable]]]]:
        """
        Detects and returns all nodes in a contract which use a variable before it is declared.
        :param contract: Contract to detect pre-declaration usage of locals within.
        :return: A list of tuples: (function, list(tuple(node, local_variable)))
        """

        # Create our result set.
        results: list[tuple[Function, list[tuple[Node, LocalVariable]]]] = []

        # Loop for each function and modifier's nodes and analyze for predeclared local variable usage.
        for function in contract.functions_and_modifiers_declared:
            predeclared_usage = self.detect_predeclared_local_usage(function)
            if predeclared_usage:
                results.append((function, predeclared_usage))

        # Return the resulting set of nodes which set array length.
        return results

    def _detect(self) -> list[Output]:
        """
        Detect usage of a local variable before it is declared.
        """
        results = []

        for contract in self.contracts:
            predeclared_usages = self.detect_predeclared_in_contract(contract)
            if predeclared_usages:
                for predeclared_usage_function, predeclared_usage_nodes in predeclared_usages:
                    for (
                        predeclared_usage_node,
                        predeclared_usage_local_variable,
                    ) in predeclared_usage_nodes:
                        info: DETECTOR_INFO = [
                            "Variable '",
                            predeclared_usage_local_variable,
                            "' in ",
                            predeclared_usage_function,
                            " potentially used before declaration: ",
                            predeclared_usage_node,
                            "\n",
                        ]

                        res = self.generate_result(info)
                        results.append(res)

        return results
