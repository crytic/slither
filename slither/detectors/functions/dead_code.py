"""
Module detecting dead code
"""

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, Function, FunctionContract
from slither.core.variables.variable import Variable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output


def _imported_vyper_modules(compilation_unit: SlitherCompilationUnit) -> set[Contract]:
    """The Vyper modules that another module of the compilation imports: an importer gets its
    own copy of their functions, declared by the imported module."""
    if not compilation_unit.is_vyper:
        return set()
    return {
        function.contract_declarer
        for function in compilation_unit.functions
        if isinstance(function, FunctionContract)
        and function.contract_declarer != function.contract
    }


class DeadCode(AbstractDetector):
    """
    Unprotected function detector
    """

    ARGUMENT = "dead-code"
    HELP = "Functions that are not used"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#dead-code"

    WIKI_TITLE = "Dead-code"
    WIKI_DESCRIPTION = """Functions that are not used.

In Vyper, the internal functions of a module that another module imports are the interface of
that module to its importers (Vyper has no private functions): they are not reported, like the
functions of a Solidity library. Analyze the contracts that import a module to check it."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Contract{
    function dead_code() internal {}
}
```
`dead_code` is not used in the contract, and make the code's review more difficult."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Remove unused functions."

    def _detect(self) -> list[Output]:
        results: list[Output] = []

        functions_used: set[str] = set()
        for contract in self.compilation_unit.contracts_derived:
            all_functionss_called = [
                f.all_internal_calls() for f in contract.functions_entry_points
            ]
            all_functions_called = [
                item.function for sublist in all_functionss_called for item in sublist
            ]
            functions_used |= {
                f.canonical_name for f in all_functions_called if isinstance(f, Function)
            }
            all_libss_called = [f.all_library_calls() for f in contract.functions_entry_points]
            all_libs_called: list[Function | Variable | None] = [
                item.function for sublist in all_libss_called for item in sublist
            ]
            functions_used |= {f.canonical_name for f in all_libs_called if isinstance(f, Function)}
        imported_modules = _imported_vyper_modules(self.compilation_unit)
        for function in sorted(self.compilation_unit.functions, key=lambda x: x.canonical_name):
            if (
                function.visibility in ["public", "external"]
                or function.is_constructor
                or function.is_fallback
                or function.is_constructor_variables
            ):
                continue
            if function.canonical_name in functions_used:
                continue
            if isinstance(function, FunctionContract) and (
                function.contract_declarer.is_from_dependency()
                or function.contract_declarer.is_library
                or function.contract_declarer in imported_modules
            ):
                continue
            # Continue if the function is not implemented because it means the contract is abstract
            if not function.is_implemented:
                continue
            # Continue if the function is virtual and is overridden by other functions
            # This indicates it's part of an inheritance design pattern where the base
            # implementation provides a default that derived contracts can override
            # Fixes: https://github.com/crytic/slither/issues/2500
            if (
                isinstance(function, FunctionContract)
                and function.is_virtual
                and function.overridden_by
            ):
                continue
            info: DETECTOR_INFO = [function, " is never used and should be removed\n"]
            res = self.generate_result(info)
            results.append(res)

        return results
