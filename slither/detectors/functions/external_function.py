from typing import Any

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Function, FunctionContract, Contract
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.declarations.structure import Structure
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.core.variables.variable import Variable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    ALL_SOLC_VERSIONS_04,
    ALL_SOLC_VERSIONS_05,
    make_solc_versions,
    DETECTOR_INFO,
)
from slither.formatters.functions.external_function import custom_format
from slither.slithir.operations import InternalDynamicCall
from slither.utils.output import Output


def _is_uninherited_base(contract: Contract) -> bool:
    """An abstract contract that nothing in scope inherits: it is written for contracts outside
    the analyzed code, which may call its public functions internally. Before solc 0.6 a
    contract is abstract when some function is not implemented."""
    is_abstract = contract.is_abstract or not contract.is_fully_implemented
    return is_abstract and not contract.is_interface and not contract.derived_contracts


class ExternalFunction(AbstractDetector):
    """
    Detect public function that could be declared as external

    IMPROVEMENT: Add InternalDynamicCall check
    https://github.com/trailofbits/slither/pull/53#issuecomment-432809950
    """

    ARGUMENT = "external-function"
    HELP = "Public function that could be declared external"
    IMPACT = DetectorClassification.OPTIMIZATION
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#public-function-that-could-be-declared-external"

    WIKI_TITLE = "Public function that could be declared external"
    WIKI_DESCRIPTION = (
        "`public` functions that are never called by the contract should be declared `external`, "
        "and its immutable parameters should be located in `calldata` to save gas. Abstract "
        "contracts that nothing in the analyzed code inherits are skipped: the contracts "
        "inheriting them may call their functions internally."
    )
    WIKI_RECOMMENDATION = "Use the `external` attribute for functions never called from the contract, and change the location of immutable parameters to `calldata` to save gas."

    VULNERABLE_SOLC_VERSIONS = (
        ALL_SOLC_VERSIONS_04 + ALL_SOLC_VERSIONS_05 + make_solc_versions(6, 0, 8)
    )

    @staticmethod
    def detect_functions_called(contract: Contract) -> list[Function | SolidityFunction]:
        """Returns a list of InternallCall, SolidityCall
            calls made in a function

        Returns:
            (list): List of all InternallCall, SolidityCall
        """
        result: list[Function | SolidityFunction] = []

        # Obtain all functions reachable by this contract.
        for func in contract.all_functions_called:
            # Loop through all internal and solidity calls in the function, add them to a list.
            for internal_call in func.internal_calls:
                if internal_call.function is not None:
                    result.append(internal_call.function)
            for solidity_call in func.solidity_calls:
                result.append(solidity_call.function)

        return result

    @staticmethod
    def _contains_internal_dynamic_call(contract: Contract) -> bool:
        """
        Checks if a contract contains a dynamic call either in a direct definition, or through inheritance.

        Returns:
            (boolean): True if this contract contains a dynamic call (including through inheritance).
        """
        for func in contract.all_functions_called:
            for node in func.nodes:
                for ir in node.irs:
                    if isinstance(ir, (InternalDynamicCall)):
                        return True
        return False

    @staticmethod
    def get_base_most_function(function: FunctionContract) -> FunctionContract:
        """
        Obtains the base function definition for the provided function. This could be used to obtain the original
        definition of a function, if the provided function is an override.

        Returns:
            (function): Returns the base-most function of a provided function. (The original definition).
        """
        # Loop through the list of inherited contracts and this contract, to find the first function instance which
        # matches this function's signature. Note here that `inheritance` is in order from most basic to most extended.
        for contract in function.contract.inheritance + [function.contract]:
            # Loop through the functions not inherited (explicitly defined in this contract).
            for f in contract.functions_declared:
                # If it matches names, this is the base most function.
                if f.full_name == function.full_name:
                    return f

        # Somehow we couldn't resolve it, which shouldn't happen, as the provided function should be found if we could
        # not find some any more basic.

        raise Exception("Could not resolve the base-most function for the provided function.")

    @staticmethod
    def get_all_function_definitions(
        base_most_function: FunctionContract,
    ) -> list[FunctionContract]:
        """
        Obtains all function definitions given a base-most function. This includes the provided function, plus any
        overrides of that function.

        Returns:
            (list): Returns any the provided function and any overriding functions defined for it.
        """
        # We assume the provided function is the base-most function, so we check all derived contracts
        # for a redefinition
        return [base_most_function] + [
            function
            for derived_contract in base_most_function.contract.derived_contracts
            for function in derived_contract.functions
            if function.full_name == base_most_function.full_name
        ]

    @staticmethod
    def function_parameters_written(function: Function) -> bool:
        return any(p in function.variables_written for p in function.parameters)

    @staticmethod
    def is_reference_type(parameter: Variable) -> bool:
        parameter_type = parameter.type
        if isinstance(parameter_type, ArrayType):
            return True
        if isinstance(parameter_type, UserDefinedType) and isinstance(
            parameter_type.type, Structure
        ):
            return True
        if str(parameter_type) in ["bytes", "string"]:
            return True
        return False

    def _memory_reference_args(self, function: FunctionContract) -> list[Variable]:
        return [
            arg
            for arg in function.parameters
            if self.is_reference_type(arg) and arg.location == "memory"
        ]

    def _is_called_from_sources(
        self, sources: list[Contract], function_definitions: set[FunctionContract]
    ) -> bool:
        for possible_source in sources:
            functions_called = self.detect_functions_called(possible_source)
            if set(functions_called) & function_definitions:
                return True
        return False

    def _build_info(
        self,
        function_definitions: list[FunctionContract],
        reference_args: list[Variable],
    ) -> DETECTOR_INFO:
        ordered = sorted(function_definitions, key=lambda x: x.canonical_name)
        function_definition = ordered[0]
        info: DETECTOR_INFO = [f"{function_definition.full_name} should be declared external:\n"]
        info += ["\t- ", function_definition, "\n"]
        if self.compilation_unit.solc_version >= "0.5.":
            info += [
                "Moreover, the following function parameters should change its data location:\n"
            ]
            for reference_arg in reference_args:
                info += [f"{reference_arg} location should be calldata\n"]
        for other_function_definition in ordered[1:]:
            info += ["\t- ", other_function_definition, "\n"]
        return info

    def _is_candidate(self, function: FunctionContract, completed_functions: set[Function]) -> bool:
        if function.is_constructor or function.visibility != "public":
            return False
        if function in completed_functions:
            return False
        # Parameters of external functions are allocated in calldata, which is immutable
        return not self.function_parameters_written(function)

    def _detect_function(
        self,
        function: FunctionContract,
        dynamic_call_contracts: set[Contract],
        completed_functions: set[Function],
    ) -> Output | None:
        """Returns a result if the function should be external; updates completed_functions."""
        reference_args = self._memory_reference_args(function)
        if not reference_args or not self._is_candidate(function, completed_functions):
            return None

        base_most_function = self.get_base_most_function(function)
        all_possible_sources = [base_most_function.contract] + (
            base_most_function.contract.derived_contracts
        )

        # Note: We mark all function definitions as the same, as they must all share visibility to override.
        all_function_definitions = set(self.get_all_function_definitions(base_most_function))
        completed_functions.update(all_function_definitions)

        # Filter false-positives: sources with dynamic calls could be calling functions internally.
        sources_with_dynamic_calls = set(all_possible_sources) & dynamic_call_contracts
        if sources_with_dynamic_calls:
            completed_functions.update(
                f
                for dyn_contract in sources_with_dynamic_calls
                for f in dyn_contract.functions
                if not f.is_constructor
            )
            return None

        if self._is_called_from_sources(all_possible_sources, all_function_definitions):
            return None

        # Some function coming from a base might already been declared as external
        public_definitions = [
            f
            for f in all_function_definitions
            if f.visibility == "public" and f.contract == f.contract_declarer
        ]
        if not public_definitions:
            return None
        return self.generate_result(self._build_info(public_definitions, reference_args))

    def _detect(self) -> list[Output]:
        results: list[Output] = []

        # All contracts with dynamic calls could potentially be calling functions internally,
        # and thus we can't assume any function in such contracts isn't called by them.
        dynamic_call_contracts = {
            contract
            for contract in self.contracts
            if self._contains_internal_dynamic_call(contract)
        }

        # Functions already processed (a base and its overrides are processed together).
        completed_functions: set[Function] = set()

        for contract in self.contracts:
            if contract in dynamic_call_contracts or _is_uninherited_base(contract):
                continue

            for function in contract.functions_declared:
                res = self._detect_function(function, dynamic_call_contracts, completed_functions)
                if res is not None:
                    results.append(res)

        return results

    @staticmethod
    def _format(compilation_unit: SlitherCompilationUnit, result: dict[str, Any]) -> None:
        custom_format(compilation_unit, result)
