"""
Module detecting dead code
"""

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, Function, FunctionContract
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


def _used_directly(function: Function) -> list[Function]:
    """Functions that function calls, its modifiers, and functions it reads as values
    (assigned to a function-type variable, passed as an argument, returned)."""
    callees = [ir.function for ir in function.internal_calls + function.library_calls]
    referenced = [value for node in function.nodes for ir in node.irs for value in ir.read]
    return [f for f in [*callees, *function.modifiers, *referenced] if isinstance(f, Function)]


def _reachable_functions(contracts: list[Contract]) -> set[Function]:
    """Functions reachable from the entry points, constructors and state variable
    initializers of contracts through calls and function values."""
    to_explore: list[Function] = []
    for contract in contracts:
        to_explore += contract.functions_entry_points
        to_explore += [
            f for f in contract.functions if f.is_constructor or f.is_constructor_variables
        ]
    reached: set[Function] = set(to_explore)
    while to_explore:
        for callee in _used_directly(to_explore.pop()):
            if callee not in reached:
                reached.add(callee)
                to_explore.append(callee)
    return reached


class DeadCode(AbstractDetector):
    """
    Dead code detector
    """

    ARGUMENT = "dead-code"
    HELP = "Functions that are not used"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#dead-code"

    WIKI_TITLE = "Dead-code"
    WIKI_DESCRIPTION = """Functions that are not used: not reachable from an entry point,
a constructor or a state variable initializer through calls or function values (a function
assigned to a function-type variable, passed as an argument or returned is used).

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

        functions_used = {
            f.canonical_name for f in _reachable_functions(self.compilation_unit.contracts_derived)
        }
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
