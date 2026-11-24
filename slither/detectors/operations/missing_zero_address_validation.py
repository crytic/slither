"""
Module detecting missing zero address validation

"""

from collections import defaultdict

from slither.analyses.data_dependency.data_dependency import is_tainted
from slither.analyses.dataflow.value_analysis import (
    ValueDriver,
    is_nonzero_before,
    value_analysis,
)
from slither.core.cfg.node import Node
from slither.core.declarations.contract import Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.variables.local_variable import LocalVariable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.slithir.operations import Send, Transfer, LowLevelCall
from slither.utils.output import Output


class MissingZeroAddressValidation(AbstractDetector):
    """
    Missing zero address validation
    """

    ARGUMENT = "missing-zero-check"
    HELP = "Missing Zero Address Validation"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#missing-zero-address-validation"
    WIKI_TITLE = "Missing zero address validation"
    WIKI_DESCRIPTION = "Detect missing zero address validation."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract C {

  modifier onlyAdmin {
    if (msg.sender != owner) throw;
    _;
  }

  function updateOwner(address newOwner) onlyAdmin external {
    owner = newOwner;
  }
}
```
Bob calls `updateOwner` without specifying the `newOwner`, so Bob loses ownership of the contract.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Check that the address is not zero."

    @staticmethod
    def _unchecked_addresses(
        values: ValueDriver, function: FunctionContract, node: Node
    ) -> list[LocalVariable]:
        """Tainted address variables read by the node that are not proven non-zero.

        The value-set analysis proves a variable non-zero if every path to the node
        checks it (directly, in a modifier, or in an internal helper), for example with
        require(var != address(0)). Variables tainted only by msg.sender are ignored.
        """
        return [
            var
            for var in node.local_variables_read
            if var.type == ElementaryType("address")
            and is_tainted(var, function, ignore_generic_taint=True)
            and not is_nonzero_before(values, node, var)
        ]

    def _detect_missing_zero_address_validation(
        self, contract: Contract
    ) -> list[tuple[FunctionContract, defaultdict[LocalVariable, list[Node]]]]:
        """
        Detects if addresses are zero address validated before use.
        :param contract: The contract to check
        :return: Functions with nodes where addresses used are not zero address validated earlier
        """
        results = []
        values = value_analysis(self.compilation_unit)

        for function in contract.functions_entry_points:
            var_nodes: defaultdict[LocalVariable, list[Node]] = defaultdict(list)

            for node in function.nodes:
                sv_addrs_written = [
                    sv
                    for sv in node.state_variables_written
                    if sv.type == ElementaryType("address")
                ]

                addr_calls = False
                for ir in node.irs:
                    if isinstance(ir, (Send, Transfer, LowLevelCall)):
                        addr_calls = True

                # Continue if no address-typed state variables are written and if no send/transfer/call
                if not sv_addrs_written and not addr_calls:
                    continue

                for var in self._unchecked_addresses(values, function, node):
                    var_nodes[var].append(node)
            if var_nodes:
                results.append((function, var_nodes))
        return results

    def _detect(self) -> list[Output]:
        """Detect if addresses are zero address validated before use.
        Returns:
            list: {'(function, node)'}
        """

        # Check derived contracts for missing zero address validation
        results = []
        for contract in self.compilation_unit.contracts_derived:
            missing_zero_address_validation = self._detect_missing_zero_address_validation(contract)
            for _, var_nodes in missing_zero_address_validation:
                for var, nodes in var_nodes.items():
                    info: DETECTOR_INFO = [var, " lacks a zero-check on ", ":\n"]
                    for node in nodes:
                        info += ["\t\t- ", node, "\n"]
                    res = self.generate_result(info)
                    results.append(res)
        return results
