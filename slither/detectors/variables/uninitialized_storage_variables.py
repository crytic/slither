"""
Module detecting uninitialized storage variables

A storage pointer declared without a value (a local, or a named return) points to slot 0. It is
reported if an operation uses it, reading or writing through it, where it may still be its
declaration: in SSA, where the version used may be version 0 of the pointer.
"""

from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.local_variable import LocalVariable
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.detectors.variables.uninitialized_local_variables import reaches_zero
from slither.slithir.variables import LocalIRVariable
from slither.utils.output import Output


def _used_uninitialized(function: FunctionContract) -> list[LocalVariable]:
    """The storage pointers declared without a value that an operation of function uses
    while they may still be their declaration."""
    candidates = {
        v
        for v in function.variables
        if v not in function.parameters and v.is_storage and v.uninitialized
    }
    used: list[LocalVariable] = []
    for node in function.nodes:
        for ir in node.irs_ssa:
            for value in ir.read:
                if not isinstance(value, LocalIRVariable):
                    continue
                pointer = value.non_ssa_version
                if (
                    pointer in candidates
                    and pointer not in used
                    and reaches_zero(function, value, set())
                ):
                    used.append(pointer)
    return used


class UninitializedStorageVars(AbstractDetector):
    ARGUMENT = "uninitialized-storage"
    HELP = "Uninitialized storage variables"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#uninitialized-storage-variables"

    WIKI_TITLE = "Uninitialized storage variables"
    WIKI_DESCRIPTION = "An uninitialized storage variable will act as a reference to the first state variable, and can override a critical variable."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Uninitialized{
    address owner = msg.sender;

    struct St{
        uint a;
    }

    function func() {
        St st;
        st.a = 0x0;
    }
}
```
Bob calls `func`. As a result, `owner` is overridden to `0`.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Initialize all storage variables."

    def _detect(self) -> list[Output]:
        """The storage pointers used where they may not be initialized"""
        results = []
        found: list[LocalVariable] = []
        for contract in self.compilation_unit.contracts:
            for function in contract.functions:
                if (
                    function.is_implemented
                    and function.contract_declarer == contract
                    and function.entry_point
                ):
                    found += [v for v in _used_uninitialized(function) if v not in found]

        for uninitialized_storage_variable in found:
            info = [
                uninitialized_storage_variable,
                " is a storage variable never initialized\n",
            ]
            json = self.generate_result(info)
            results.append(json)

        return results
