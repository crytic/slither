from typing import TYPE_CHECKING, Optional

from slither.core.declarations.natspec import parse_natspec
from slither.analyses.storage_pointer.propagation import is_reference_type
from slither.core.variables.data_location import DataLocation
from slither.core.declarations.custom_error import CustomError
from slither.core.variables.local_variable import LocalVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.variables.local_variable import LocalVariableSolc

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.slither_compilation_unit_solc import SolidityCompilationUnit


# Part of the code was copied from the function parsing
# In the long term we should refactor these two classes to merge the duplicated code


class CustomErrorSolc(CallerContextExpression):
    def __init__(
        self,
        custom_error: CustomError,
        custom_error_data: n.ErrorDefinition,
        contract_parser: Optional["ContractSolc"],
        slither_parser: "SolidityCompilationUnit",
    ) -> None:
        self._slither_parser: SolidityCompilationUnit = slither_parser
        self._custom_error = custom_error
        custom_error.name = custom_error_data.name
        custom_error.natspec = parse_natspec(custom_error_data.documentation)
        self._contract_parser = contract_parser
        self._params_was_analyzed = False

        self._custom_error_data = custom_error_data

    def analyze_params(self) -> None:
        # Can be re-analyzed due to inheritance
        if self._params_was_analyzed:
            return

        self._params_was_analyzed = True

        self._parse_params(self._custom_error_data.parameters)

    @property
    def contract_parser(self) -> Optional["ContractSolc"]:
        return self._contract_parser

    def _parse_params(self, params: n.ParameterList) -> None:
        for param in params.parameters:
            local_var = self._add_param(param)
            self._custom_error.add_parameters(local_var.underlying_variable)

        self._custom_error.set_solidity_sig()

    def _add_param(self, param: n.VariableDeclaration) -> LocalVariableSolc:
        local_var = LocalVariable()
        local_var.set_offset(param.src, self._slither_parser.compilation_unit)

        local_var_parser = LocalVariableSolc(local_var, param)
        local_var_parser.analyze(self)

        # Before solc 0.5, a reference type parameter without a location is in memory
        # (https://docs.soliditylang.org/en/v0.4.24/types.html#data-location). A value type
        # has no location.
        if local_var.location is DataLocation.DEFAULT and is_reference_type(local_var.type):
            local_var.set_location(DataLocation.MEMORY)

        return local_var_parser

    @property
    def underlying_custom_error(self) -> CustomError:
        return self._custom_error

    @property
    def slither_parser(self) -> "SolidityCompilationUnit":
        return self._slither_parser

    @property
    def compilation_unit(self) -> "SlitherCompilationUnit":
        return self._custom_error.compilation_unit
