from slither.core.compilation_unit import SlitherCompilationUnit
from collections.abc import Iterable
from typing import Any
import re
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.formatters.naming_convention.naming_convention import custom_format
from slither.core.declarations import Contract, Enum, Event, Function, Structure
from slither.core.variables.state_variable import StateVariable
from slither.utils.output import Output, SupportedOutput


class NamingConvention(AbstractDetector):
    """
    Check if naming conventions are followed
    https://solidity.readthedocs.io/en/v0.4.25/style-guide.html?highlight=naming_convention%20convention#naming_convention-conventions

    Exceptions:
    - Allow constant variables name/symbol/decimals to be lowercase (ERC20)
    - Allow '_' at the beginning of the mixed_case match for private variables and unused parameters
    - Ignore echidna properties (functions with names starting 'echidna_' or 'crytic_'
    """

    ARGUMENT = "naming-convention"
    HELP = "Conformity to Solidity naming conventions"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH
    LANGUAGE = "solidity"
    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#conformance-to-solidity-naming-conventions"

    WIKI_TITLE = "Conformance to Solidity naming conventions"

    # region wiki_description
    WIKI_DESCRIPTION = """
Solidity defines a [naming convention](https://solidity.readthedocs.io/en/v0.4.25/style-guide.html#naming-conventions) that should be followed.
#### Rule exceptions
- Allow constant variable name/symbol/decimals to be lowercase (`ERC20`).
- Allow `_` at the beginning of the `mixed_case` match for private variables and unused parameters."""
    # endregion wiki_description

    WIKI_RECOMMENDATION = "Follow the Solidity [naming convention](https://solidity.readthedocs.io/en/v0.4.25/style-guide.html#naming-conventions)."

    STANDARD_JSON = False

    @staticmethod
    def is_cap_words(name: str) -> bool:
        return re.search("^[A-Z]([A-Za-z0-9]+)?_?$", name) is not None

    @staticmethod
    def is_immutable_naming(name: str) -> bool:
        return re.search("^i_[a-z]([A-Za-z0-9]+)?_?$", name) is not None

    @staticmethod
    def is_state_naming(name: str) -> bool:
        return re.search("^s_[a-z]([A-Za-z0-9]+)?_?$", name) is not None

    @staticmethod
    def is_mixed_case(name: str) -> bool:
        return re.search("^[a-z]([A-Za-z0-9]+)?_?$", name) is not None

    @staticmethod
    def is_mixed_case_with_underscore(name: str) -> bool:
        # Allow _ at the beginning to represent private variable
        # or unused parameters
        return re.search("^[_]?[a-z]([A-Za-z0-9]+)?_?$", name) is not None

    @staticmethod
    def is_upper_case_with_underscores(name: str) -> bool:
        return re.search("^[A-Z0-9_]+_?$", name) is not None

    @staticmethod
    def should_avoid_name(name: str) -> bool:
        return re.search("^[lOI]$", name) is not None

    def _report(
        self, info: DETECTOR_INFO, obj: SupportedOutput, target: str, convention: str
    ) -> Output:
        res = self.generate_result(info)
        res.add(obj, {"target": target, "convention": convention})
        return res

    def _detect_cap_words(
        self, kind: str, target: str, objs: Iterable[Contract | Structure | Event | Enum]
    ) -> list[Output]:
        return [
            self._report([f"{kind} ", obj, " is not in CapWords\n"], obj, target, "CapWords")
            for obj in objs
            if not self.is_cap_words(obj.name)
        ]

    def _detect_function_name(self, func: Function) -> list[Output]:
        if self.is_mixed_case(func.name):
            return []
        if func.visibility in ["internal", "private"] and self.is_mixed_case_with_underscore(
            func.name
        ):
            return []
        if func.name.startswith(("echidna_", "crytic_")):
            return []
        info: DETECTOR_INFO = ["Function ", func, " is not in mixedCase\n"]
        return [self._report(info, func, "function", "mixedCase")]

    def _detect_parameters(self, func: Function) -> list[Output]:
        results = []
        for argument in func.parameters:
            # Ignore parameter names that are not specified i.e. empty strings
            argument_name = argument.name
            if argument_name is None or argument_name == "":
                continue
            if argument in func.variables_read_or_written:
                correct_naming = self.is_mixed_case(argument_name)
            else:
                correct_naming = self.is_mixed_case_with_underscore(argument_name)
            if not correct_naming:
                info: DETECTOR_INFO = ["Parameter ", argument, " is not in mixedCase\n"]
                results.append(self._report(info, argument, "parameter", "mixedCase"))
        return results

    def _detect_functions(self, contract: Contract) -> list[Output]:
        results = []
        for func in contract.functions_declared:
            if func.is_constructor:
                continue
            if func.internal_scope:
                # Synthetic function defined inside inline assembly.
                # Names of these functions and their parameters are
                # parser-mangled artifacts, not source identifiers.
                continue
            results.extend(self._detect_function_name(func))
            results.extend(self._detect_parameters(func))
        return results

    def _detect_constant(self, var: StateVariable, var_name: str) -> list[Output]:
        # For ERC20 compatibility
        if var_name in ["symbol", "name", "decimals"]:
            return []
        if var.visibility == "public":
            return []
        if self.is_upper_case_with_underscores(var_name):
            return []
        info: DETECTOR_INFO = ["Constant ", var, " is not in UPPER_CASE_WITH_UNDERSCORES\n"]
        return [self._report(info, var, "variable_constant", "UPPER_CASE_WITH_UNDERSCORES")]

    def _is_state_variable_name_correct(self, var: StateVariable, var_name: str) -> bool:
        if var.visibility not in ["private", "internal"]:
            return self.is_mixed_case(var_name)
        correct_naming = self.is_mixed_case_with_underscore(var_name) or self.is_state_naming(
            var_name
        )
        if not correct_naming and var.is_immutable:
            correct_naming = self.is_immutable_naming(var_name)
        return correct_naming

    def _detect_state_variables(self, contract: Contract) -> list[Output]:
        results = []
        for var in contract.state_variables_declared:
            var_name = var.name
            if var_name is None:
                continue
            if self.should_avoid_name(var_name):
                info: DETECTOR_INFO = [
                    "Variable ",
                    var,
                    " is single letter l, O, or I, which should not be used\n",
                ]
                results.append(self._report(info, var, "variable", "l_O_I_should_not_be_used"))

            if var.is_constant is True:
                results.extend(self._detect_constant(var, var_name))
            elif not self._is_state_variable_name_correct(var, var_name):
                info = ["Variable ", var, " is not in mixedCase\n"]
                results.append(self._report(info, var, "variable", "mixedCase"))
        return results

    def _detect(self) -> list[Output]:
        results: list[Output] = []
        for contract in self.contracts:
            results.extend(self._detect_cap_words("Contract", "contract", [contract]))
            results.extend(
                self._detect_cap_words("Struct", "structure", contract.structures_declared)
            )
            results.extend(self._detect_cap_words("Event", "event", contract.events_declared))
            results.extend(self._detect_functions(contract))
            results.extend(self._detect_state_variables(contract))
            results.extend(self._detect_cap_words("Enum", "enum", contract.enums_declared))
            for modifier in contract.modifiers_declared:
                if not self.is_mixed_case(modifier.name):
                    info: DETECTOR_INFO = ["Modifier ", modifier, " is not in mixedCase\n"]
                    results.append(self._report(info, modifier, "modifier", "mixedCase"))

        return results

    @staticmethod
    def _format(compilation_unit: SlitherCompilationUnit, result: dict[str, Any]) -> None:
        custom_format(compilation_unit, result)
