"""
Module detecting unused state variables
"""

from typing import Any

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Function
from slither.core.declarations.contract import Contract
from slither.analyses.constant_value import length_state_variables
from slither.core.solidity_types.type import Type
from slither.core.variables import Variable
from slither.core.variables.state_variable import StateVariable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.formatters.variables.unused_state_variables import custom_format
from slither.utils.output import Output


def detect_unused(contract: Contract) -> list[StateVariable]:
    # Get all the variables read in all the functions and modifiers

    all_functions: list[Function] = [*contract.all_functions_called, *contract.modifiers]
    variables_used_ = [x.state_variables_read for x in all_functions]
    variables_used_ += [
        x.state_variables_written for x in all_functions if not x.is_constructor_variables
    ]

    array_candidates_ = [x.variables for x in all_functions]
    array_candidates: list[Variable] = [i for sl in array_candidates_ for i in sl]
    array_candidates += contract.state_variables
    # Constants used in array lengths (Vyper's DynArray[T, N] too)
    array_state_variables = [
        v
        for x in array_candidates
        if isinstance(x.type, Type)
        for v in length_state_variables(x.type)
    ]

    # Flat list
    variables_used: list[StateVariable] = [item for sublist in variables_used_ for item in sublist]
    variables_used = list(dict.fromkeys(variables_used + array_state_variables))

    # If the contract is abstract, only consider private variables as other visibilities may be used in dependencies
    if contract.is_abstract:
        return [
            x
            for x in contract.state_variables
            if x not in variables_used and x.visibility == "private"
        ]

    # Return the variables unused that are not public
    return [
        x for x in contract.state_variables if x not in variables_used and x.visibility != "public"
    ]


class UnusedStateVars(AbstractDetector):
    """
    Unused state variables detector
    """

    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "unused-state"
    HELP = "Unused state variables"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#unused-state-variable"

    WIKI_TITLE = "Unused state variable"
    WIKI_DESCRIPTION = "Unused state variable."
    WIKI_EXPLOIT_SCENARIO = ""
    WIKI_RECOMMENDATION = "Remove unused state variables."

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detect unused state variables"""
        results: list[Output] = []
        if contract.is_signature_only() or contract.is_library:
            return results
        unusedVars = detect_unused(contract)
        if unusedVars:
            for var in unusedVars:
                info: DETECTOR_INFO = [var, " is never used in ", contract, "\n"]
                json = self.generate_result(info)
                results.append(json)
        return results

    @staticmethod
    def _format(compilation_unit: SlitherCompilationUnit, result: dict[str, Any]) -> None:
        custom_format(compilation_unit, result)
