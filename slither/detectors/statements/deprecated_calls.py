"""
Module detecting deprecated standards.
"""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.contract import Contract
from slither.core.declarations.solidity_variables import (
    SolidityFunction,
    SolidityVariable,
    SolidityVariableComposed,
)
from slither.core.variables import StateVariable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import LowLevelCall, Operation, SolidityCall
from slither.utils.output import Output
from slither.utils import shadow


# Reference: https://smartcontractsecurity.github.io/SWC-registry/docs/SWC-111
class DeprecatedStandards(AbstractDetector):
    """
    Use of Deprecated Standards
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "deprecated-standards"
    HELP = "Deprecated Solidity Standards"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH
    LANGUAGE = "solidity"
    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#deprecated-standards"

    WIKI_TITLE = "Deprecated standards"
    WIKI_DESCRIPTION = "Detect the usage of deprecated standards."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract ContractWithDeprecatedReferences {
    // Deprecated: Change block.blockhash() -> blockhash()
    bytes32 globalBlockHash = block.blockhash(0);

    // Deprecated: Change constant -> view
    function functionWithDeprecatedThrow() public constant {
        // Deprecated: Change msg.gas -> gasleft()
        if(msg.gas == msg.value) {
            // Deprecated: Change throw -> revert()
            throw;
        }
    }

    // Deprecated: Change constant -> view
    function functionWithDeprecatedReferences() public constant {
        // Deprecated: Change sha3() -> keccak256()
        bytes32 sha3Result = sha3("test deprecated sha3 usage");

        // Deprecated: Change callcode() -> delegatecall()
        address(this).callcode();

        // Deprecated: Change suicide() -> selfdestruct()
        suicide(address(0));
    }
}
```"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Replace all uses of deprecated symbols."

    # The format for the following deprecated lists is [(detecting_signature, original_text, recommended_text)]
    DEPRECATED_SOLIDITY_VARIABLE = [
        ("block.blockhash", "block.blockhash()", "blockhash()"),
        ("msg.gas", "msg.gas", "gasleft()"),
    ]
    DEPRECATED_SOLIDITY_FUNCTIONS = [
        ("suicide(address)", "suicide()", "selfdestruct()"),
        ("sha3()", "sha3()", "keccak256()"),
    ]
    DEPRECATED_NODE_TYPES = [(NodeType.THROW, "throw", "revert()")]
    DEPRECATED_LOW_LEVEL_CALLS = [("callcode", "callcode", "delegatecall")]

    def detect_deprecation_in_irs(self, irs: list[Operation]) -> list[tuple[str, str, str]]:
        """Detects if operations make use of any deprecated standards.

        Returns:
            list of tuple: (detecting_signature, original_text, recommended_text)"""
        used: set[object] = set()
        for ir in irs:
            used.update(value for value in ir.read if isinstance(value, SolidityVariable))
            if isinstance(ir, SolidityCall):
                used.add(ir.function)

        results = []

        for dep_var in self.DEPRECATED_SOLIDITY_VARIABLE:
            if SolidityVariableComposed(dep_var[0]) in used:
                results.append(dep_var)
        for dep_func in self.DEPRECATED_SOLIDITY_FUNCTIONS:
            if SolidityFunction(dep_func[0]) in used:
                results.append(dep_func)

        return results

    def _shadow_deprecation(
        self, irs: list[Operation], expression: object, context: object
    ) -> list[tuple[str, str, str]]:
        new = self.detect_deprecation_in_irs(irs)
        if shadow.ENABLED:
            shadow.check(
                "deprecated", str(new), str(shadow.old_deprecations(self, expression)), context
            )
        return new

    def detect_deprecated_references_in_node(
        self, node: Node
    ) -> list[tuple[str | NodeType, str, str]]:
        """Detects if a node makes use of any deprecated standards.

        Returns:
            list of tuple: (detecting_signature, original_text, recommended_text)"""
        # Define our results list
        results: list[tuple[str | NodeType, str, str]] = []

        results += self._shadow_deprecation(node.irs, node.expression, node)

        # Check if there is usage of any deprecated solidity variables or functions
        for dep_node in self.DEPRECATED_NODE_TYPES:
            if node.type == dep_node[0]:
                results.append(dep_node)

        return results

    def detect_deprecated_references_in_contract(
        self, contract: Contract
    ) -> list[
        tuple[StateVariable, list[tuple[str, str, str]]]
        | tuple[Node, list[tuple[str | NodeType, str, str]]]
    ]:
        """Detects the usage of any deprecated built-in symbols.

        Returns:
            list of tuple: (state_variable | node, (detecting_signature, original_text, recommended_text))"""
        results: list[
            tuple[StateVariable, list[tuple[str, str, str]]]
            | tuple[Node, list[tuple[str | NodeType, str, str]]]
        ] = []

        for state_variable in contract.state_variables_declared:
            deprecated_results = self._shadow_deprecation(
                state_variable.initializer_irs, state_variable.expression, state_variable
            )
            if deprecated_results:
                results.append((state_variable, deprecated_results))

        # Loop through all functions + modifiers in this contract.

        for function in contract.functions_and_modifiers_declared:
            # Loop through each node in this function.
            for node in function.nodes:
                # Detect deprecated references in the node.
                deprecated_results_node = self.detect_deprecated_references_in_node(node)

                # Detect additional deprecated low-level-calls.
                for ir in node.irs_of(LowLevelCall):
                    for dep_llc in self.DEPRECATED_LOW_LEVEL_CALLS:
                        if ir.function_name == dep_llc[0]:
                            deprecated_results_node.append(dep_llc)

                # If we have any results from this iteration, add them to our results list.
                if deprecated_results_node:
                    results.append((node, deprecated_results_node))

        return results

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detects if an expression makes use of any deprecated standards.

        Recursively visit the calls
        Returns:
            list: {'vuln', 'filename,'contract','func', 'deprecated_references'}

        """
        results: list[Output] = []
        deprecated_references = self.detect_deprecated_references_in_contract(contract)
        if deprecated_references:
            for deprecated_reference in deprecated_references:
                source_object = deprecated_reference[0]
                deprecated_entries = deprecated_reference[1]
                info: DETECTOR_INFO = ["Deprecated standard detected ", source_object, ":\n"]

                for _dep_id, original_desc, recommended_disc in deprecated_entries:
                    info += [
                        f'\t- Usage of "{original_desc}" should be replaced with "{recommended_disc}"\n'
                    ]

                res = self.generate_result(info)
                results.append(res)
        return results
