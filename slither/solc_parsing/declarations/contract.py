import logging
from dataclasses import replace
from functools import partial
import re
from typing import TYPE_CHECKING, TypeVar
from collections.abc import Callable, Sequence

from slither.core.declarations import (
    Modifier,
    EventContract,
    EnumContract,
    StructureContract,
)
from slither.core.declarations.contract import Contract
from slither.core.declarations.custom_error_contract import CustomErrorContract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types import ElementaryType, TypeAliasContract, UserDefinedType
from slither.core.variables.state_variable import StateVariable
from slither.core.expressions.expression import Expression
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.declarations.custom_error import CustomErrorSolc
from slither.solc_parsing.declarations.event_contract import EventContractSolc
from slither.solc_parsing.declarations.function import FunctionSolc
from slither.solc_parsing.declarations.modifier import ModifierSolc
from slither.solc_parsing.declarations.structure_contract import StructureContractSolc
from slither.solc_parsing.exceptions import ParsingError, VariableNotFound
from slither.solc_parsing.solidity_types.type_parsing import parse_type
from slither.solc_parsing.variables.state_variable import StateVariableSolc
from slither.solc_parsing.expressions.expression_parsing import parse_expression
from slither.utils.using_for import USING_FOR_KEY
from slither.visitors.expression.constants_folding import ConstantFolding, NotConstant

LOGGER = logging.getLogger("ContractSolcParsing")

# The declaration (FunctionContract or Modifier) and parser (FunctionSolc or ModifierSolc)
# created for each inherited function or modifier
_ElemT = TypeVar("_ElemT", bound=FunctionContract)
_ElemParserT = TypeVar("_ElemParserT", bound=FunctionSolc)

if TYPE_CHECKING:
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc
    from slither.core.compilation_unit import SlitherCompilationUnit


def _base_constructor_invocation(base: n.InheritanceSpecifier) -> n.ModifierInvocation:
    """The base constructor call "A(1)" of "contract B is A(1)", as in "constructor() A(1)"."""
    name = base.base_name
    modifier_name: n.Identifier | n.IdentifierPath
    if isinstance(name, n.IdentifierPath):
        modifier_name = name
    else:
        modifier_name = n.Identifier(
            src=name.src,
            name=name.name or name.type_string.removeprefix("contract "),
            referenced_declaration=name.referenced_declaration,
            type_string=f"type({name.type_string})",
        )
    return n.ModifierInvocation(
        src=base.src,
        modifier_name=modifier_name,
        arguments=base.arguments,
        in_inheritance_list=True,
    )


def _is_constructor(function: n.FunctionDefinition, contract: n.ContractDefinition) -> bool:
    # Before 0.4.22 (and until 0.5) a constructor is a function named after its contract
    return function.kind == "constructor" or (
        function.kind == "function" and function.name == contract.name
    )


def _implicit_constructor(contract: n.ContractDefinition, src: str) -> n.FunctionDefinition:
    def empty() -> n.ParameterList:
        return n.ParameterList(src=src, parameters=[])

    return n.FunctionDefinition(
        src=src,
        name="",
        kind="constructor",
        state_mutability="nonpayable",
        visibility="public",
        virtual=False,
        parameters=empty(),
        return_parameters=empty(),
        modifiers=[],
        body=n.Block(src=src, statements=[]),
        base_functions=[],
        overrides=[],
        implicit=True,
    )


def with_base_constructor_calls(
    contract: n.ContractDefinition, functions: list[n.FunctionDefinition]
) -> list[n.FunctionDefinition]:
    """
    The functions of the contract, where the constructor also calls the base constructors that
    the inheritance list gives arguments to, like "constructor() A(1)" does. A contract without
    a constructor gets an implicit one to hold these calls.

    The base constructor calls are sorted like the bases in the linearization (most derived
    first): solc evaluates the arguments in that order, before any constructor runs.
    """
    calls = _inheritance_list_calls(contract)
    constructor = _find_constructor(contract, functions)
    if not calls and constructor is None:
        return functions
    if constructor is None:
        constructor = _implicit_constructor(contract, calls[0].src)
        functions = [*functions, constructor]
    updated = _add_base_constructor_calls(constructor, calls, contract.linearized_base_contracts)
    return [updated if f is constructor else f for f in functions]


def _inheritance_list_calls(contract: n.ContractDefinition) -> list[n.ModifierInvocation]:
    return [
        _base_constructor_invocation(b)
        for b in contract.base_contracts
        if b.arguments is not None and len(b.arguments) > 0
    ]


def _find_constructor(
    contract: n.ContractDefinition, functions: list[n.FunctionDefinition]
) -> n.FunctionDefinition | None:
    return next((f for f in functions if _is_constructor(f, contract)), None)


def _linearization_position(invocation: n.ModifierInvocation, order: list[int]) -> int:
    """Position of the invoked base contract in the linearization, -1 for a modifier"""
    referenced = invocation.modifier_name.referenced_declaration
    if referenced is None or referenced not in order:
        return -1
    return order.index(referenced)


def _add_base_constructor_calls(
    constructor: n.FunctionDefinition, calls: list[n.ModifierInvocation], order: list[int]
) -> n.FunctionDefinition:
    position = partial(_linearization_position, order=order)
    bases = [m for m in constructor.modifiers if position(m) > 0]
    # Before 0.5 a base can get arguments twice: solc uses the constructor's
    given = {position(m) for m in bases}
    bases += [call for call in calls if position(call) not in given]
    modifiers = [m for m in constructor.modifiers if position(m) <= 0]
    # Modifiers first: each base constructor call is inserted before them in the CFG
    return replace(constructor, modifiers=modifiers + sorted(bases, key=position))


class ContractSolc(CallerContextExpression):
    def __init__(
        self,
        slither_parser: "SlitherCompilationUnitSolc",
        contract: Contract,
        data: n.ContractDefinition,
    ) -> None:
        self._contract = contract
        self._slither_parser = slither_parser
        self._data = data

        self._functionsNotParsed: list[n.FunctionDefinition] = []
        self._modifiersNotParsed: list[n.ModifierDefinition] = []
        self._functions_no_params: list[FunctionSolc] = []
        self._modifiers_no_params: list[ModifierSolc] = []
        self._eventsNotParsed: list[n.EventDefinition] = []
        self._variablesNotParsed: list[n.VariableDeclaration] = []
        self._enumsNotParsed: list[n.EnumDefinition] = []
        self._structuresNotParsed: list[n.StructDefinition] = []
        self._usingForNotParsed: list[n.UsingForDirective] = []
        self._customErrorsNotParsed: list[n.ErrorDefinition] = []

        self._functions_parser: list[FunctionSolc] = []
        self._modifiers_parser: list[ModifierSolc] = []
        self._structures_parser: list[StructureContractSolc] = []
        self._custom_errors_parser: list[CustomErrorSolc] = []

        self._storage_layout_parsed_expression: Expression | None = None

        self._is_analyzed: bool = False

        # use to remap inheritance id
        self._remapping: dict[int, str] = {}

        # (referencedDeclaration, offset)
        self.baseContracts: list[tuple[int, str]] = []
        self.baseConstructorContractsCalled: list[int] = []
        self._linearized_base_contracts: list[int]

        self._variables_parser: list[StateVariableSolc] = []

        # Export info
        self._contract.name = self._data.name
        self._handle_comment(self._data.documentation)

        if self._data.id is not None:
            self._contract.id = self._data.id

        self._parse_contract_info()
        self._parse_contract_items()

    ###################################################################################
    ###################################################################################
    # region General Properties
    ###################################################################################
    ###################################################################################

    @property
    def is_analyzed(self) -> bool:
        return self._is_analyzed

    def set_is_analyzed(self, is_analyzed: bool) -> None:
        self._is_analyzed = is_analyzed

    @property
    def underlying_contract(self) -> Contract:
        return self._contract

    @property
    def linearized_base_contracts(self) -> list[int]:
        return self._linearized_base_contracts

    @property
    def compilation_unit(self) -> "SlitherCompilationUnit":
        return self._contract.compilation_unit

    @property
    def slither_parser(self) -> "SlitherCompilationUnitSolc":
        return self._slither_parser

    @property
    def functions_parser(self) -> list["FunctionSolc"]:
        return self._functions_parser

    @property
    def modifiers_parser(self) -> list["ModifierSolc"]:
        return self._modifiers_parser

    @property
    def structures_not_parsed(self) -> list[n.StructDefinition]:
        return self._structuresNotParsed

    @property
    def enums_not_parsed(self) -> list[n.EnumDefinition]:
        return self._enumsNotParsed

    ###################################################################################
    ###################################################################################
    # region AST
    ###################################################################################
    ###################################################################################

    @property
    def remapping(self) -> dict[int, str]:
        return self._remapping

    # endregion
    ###################################################################################
    ###################################################################################
    # region SlithIR
    ###################################################################################
    ###################################################################################

    def _parse_contract_info(self) -> None:
        data = self._data

        self._contract.is_interface = data.contract_kind == "interface"
        if data.contract_kind == "library":
            self._contract.is_library = True
        if data.contract_kind is not None:
            self._contract.contract_kind = data.contract_kind

        self._contract.is_fully_implemented = data.fully_implemented
        self._linearized_base_contracts = data.linearized_base_contracts

        if data.storage_layout_base_slot is not None:
            # For now we care only about the actual value, hence we immediately parse the expression
            # and ConstantFold it later on since it could be using a TopLevel variable
            self._storage_layout_parsed_expression = parse_expression(
                data.storage_layout_base_slot, self
            )

        self._contract.is_abstract = data.abstract

        # Parse base contract information
        self._parse_base_contract_info()

        # trufle does some re-mapping of id
        if self._slither_parser.is_compact_ast:
            for base in data.base_contracts:
                base_name = base.base_name
                if base_name.referenced_declaration is not None and base_name.name is not None:
                    self._remapping[base_name.referenced_declaration] = base_name.name

    def _parse_base_contract_info(self) -> None:
        # Parse base contracts (immediate, non-linearized)
        for base_contract in self._data.base_contracts:
            # Obtain our contract reference and add it to our base contract list
            referenced_declaration = base_contract.base_name.referenced_declaration
            if referenced_declaration is None:
                continue
            self.baseContracts.append((referenced_declaration, base_contract.base_name.src))

            # If we have defined arguments in our arguments object, this is a constructor invocation.
            # (note: 'arguments' can be [], which is not the same as None. [] implies a constructor was
            #  called with no arguments, while None implies no constructor was called).
            if base_contract.arguments is not None:
                self.baseConstructorContractsCalled.append(referenced_declaration)

    def _parse_contract_items(self) -> None:
        for item in self._data.nodes:
            match item:
                case n.FunctionDefinition():
                    self._functionsNotParsed.append(item)
                case n.ModifierDefinition():
                    self._modifiersNotParsed.append(item)
                case n.EventDefinition():
                    self._eventsNotParsed.append(item)
                case n.VariableDeclaration():
                    self._variablesNotParsed.append(item)
                case n.EnumDefinition():
                    self._enumsNotParsed.append(item)
                case n.StructDefinition():
                    self._structuresNotParsed.append(item)
                case n.UsingForDirective():
                    self._usingForNotParsed.append(item)
                case n.ErrorDefinition():
                    self._customErrorsNotParsed.append(item)
                case n.UserDefinedValueTypeDefinition():
                    self._parse_type_alias(item)

    def parse_type_alias(self) -> None:
        # We keep parse_ in the name just to keep the naming convention even if we already parsed them initially.
        # Here we only update the current contract type_aliases_as_dict with the fathers' values
        # It's useful to keep using the same pattern anyway as we know all the fathers have been analyzed
        for father in self._contract.inheritance_reverse:
            self._contract.type_aliases_as_dict.update(father.type_aliases_as_dict)

    def _parse_type_alias(self, item: n.UserDefinedValueTypeDefinition) -> None:
        original_type = ElementaryType(item.underlying_type.name)

        # For user defined types defined at the contract level the lookup can be done
        # Using the name or the canonical name
        # For example during the type parsing the canonical name
        # Note that Solidity allows shadowing of user defined types
        # Between top level and contract definitions
        alias = item.name
        alias_canonical = self._contract.name + "." + item.name

        type_alias = TypeAliasContract(original_type, alias, self.underlying_contract)
        type_alias.set_offset(item.src, self.compilation_unit)
        self._contract.type_aliases_as_dict[alias] = type_alias
        self._contract.file_scope.type_aliases[alias_canonical] = type_alias

    def _parse_struct(self, struct: n.StructDefinition) -> None:
        st = StructureContract(self._contract.compilation_unit)
        st.set_contract(self._contract)
        st.set_offset(struct.src, self._contract.compilation_unit)

        st_parser = StructureContractSolc(st, struct, self)
        self._contract.structures_as_dict[st.name] = st
        self._structures_parser.append(st_parser)

    def parse_structs(self) -> None:
        for father in self._contract.inheritance_reverse:
            self._contract.structures_as_dict.update(father.structures_as_dict)

        for struct in self._structuresNotParsed:
            self._parse_struct(struct)
        self._structuresNotParsed = []

    def _parse_custom_error(self, custom_error: n.ErrorDefinition) -> None:
        ce = CustomErrorContract(self.compilation_unit)
        ce.set_contract(self._contract)
        ce.set_offset(custom_error.src, self.compilation_unit)

        ce_parser = CustomErrorSolc(ce, custom_error, self, self._slither_parser)
        self._contract.custom_errors_as_dict[ce.name] = ce
        self._custom_errors_parser.append(ce_parser)

    def parse_custom_errors(self) -> None:
        for father in self._contract.inheritance_reverse:
            self._contract.custom_errors_as_dict.update(father.custom_errors_as_dict)

        for custom_error in self._customErrorsNotParsed:
            self._parse_custom_error(custom_error)
        self._customErrorsNotParsed = []

    def parse_state_variables(self) -> None:
        for father in self._contract.inheritance_reverse:
            self._contract.variables_as_dict.update(
                {
                    name: v
                    for name, v in father.variables_as_dict.items()
                    if v.visibility != "private"
                }
            )
            self._contract.add_state_variables_ordered(
                [
                    var
                    for var in father.state_variables_ordered
                    if var not in self._contract.state_variables_ordered
                ]
            )

        for varNotParsed in self._variablesNotParsed:
            self._parse_state_variable(varNotParsed)

    def _parse_state_variable(self, variable_data: n.VariableDeclaration) -> None:
        var = StateVariable()
        var.set_offset(variable_data.src, self._contract.compilation_unit)
        var.set_contract(self._contract)

        var_parser = StateVariableSolc(var, variable_data)
        self._variables_parser.append(var_parser)

        assert var.name is not None and var.name != ""
        if var_parser.reference_id is not None:
            self._contract.state_variables_by_ref_id[var_parser.reference_id] = var
        self._contract.variables_as_dict[var.name] = var
        self._contract.add_state_variables_ordered([var])

    def _parse_modifier(self, modifier_data: n.ModifierDefinition) -> None:
        modif = Modifier(self._contract.compilation_unit)
        modif.set_offset(modifier_data.src, self._contract.compilation_unit)
        modif.set_contract(self._contract)
        modif.set_contract_declarer(self._contract)

        modif_parser = ModifierSolc(modif, modifier_data, self, self.slither_parser)
        self._contract.compilation_unit.add_modifier(modif)
        self._modifiers_no_params.append(modif_parser)
        self._modifiers_parser.append(modif_parser)

        self._slither_parser.add_function_or_modifier_parser(modif_parser)

    def parse_modifiers(self) -> None:
        for modifier in self._modifiersNotParsed:
            self._parse_modifier(modifier)
        self._modifiersNotParsed = []

    def _parse_function(self, function_data: n.FunctionDefinition) -> None:
        func = FunctionContract(self._contract.compilation_unit)
        func.set_offset(function_data.src, self._contract.compilation_unit)
        func.set_contract(self._contract)
        func.set_contract_declarer(self._contract)

        func_parser = FunctionSolc(func, function_data, self, self._slither_parser)
        self._contract.compilation_unit.add_function(func)
        self._functions_no_params.append(func_parser)
        self._functions_parser.append(func_parser)

        self._slither_parser.add_function_or_modifier_parser(func_parser)

    def parse_functions(self) -> None:
        for function in with_base_constructor_calls(self._data, self._functionsNotParsed):
            self._parse_function(function)

        self._functionsNotParsed = []

    # endregion
    ###################################################################################
    ###################################################################################
    # region Analyze
    ###################################################################################
    ###################################################################################

    def log_incorrect_parsing(self, error: str) -> None:
        if self._contract.compilation_unit.core.disallow_partial:
            raise ParsingError(error)
        LOGGER.error(error)
        self._contract.is_incorrectly_constructed = True

    def analyze_storage_layout(self) -> None:
        if self._storage_layout_parsed_expression is not None:
            try:
                slot = (
                    ConstantFolding(self._storage_layout_parsed_expression, "uint256")
                    .result()
                    .value
                )
                # Folded as uint256, so the value is an int
                assert isinstance(slot, int)
                self._contract.custom_storage_layout = slot
            except NotConstant as e:
                self.log_incorrect_parsing(
                    f"Error when folding the custom storage layout value {e}"
                )

    def analyze_content_modifiers(self) -> None:
        try:
            for modifier_parser in self._modifiers_parser:
                modifier_parser.analyze_content()
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing modifier {e}")

    def analyze_content_functions(self) -> None:
        try:
            for function_parser in self._functions_parser:
                function_parser.analyze_content()
        except (VariableNotFound, KeyError, ParsingError) as e:
            self.log_incorrect_parsing(f"Missing function {e}")

    def analyze_params_modifiers(self) -> None:
        try:
            elements_no_params = self._modifiers_no_params
            getter = lambda c: c.modifiers_parser
            getter_available = lambda c: c.modifiers_declared
            Cls = Modifier
            Cls_parser = ModifierSolc
            modifiers = self._analyze_params_elements(
                elements_no_params,
                getter,
                getter_available,
                Cls,
                Cls_parser,
                self._modifiers_parser,
            )
            self._contract.set_modifiers(modifiers)
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing params {e}")
        self._modifiers_no_params = []

    def analyze_params_functions(self) -> None:
        try:
            elements_no_params = self._functions_no_params
            getter = lambda c: c.functions_parser
            getter_available = lambda c: c.functions_declared
            Cls = FunctionContract
            Cls_parser = FunctionSolc
            functions = self._analyze_params_elements(
                elements_no_params,
                getter,
                getter_available,
                Cls,
                Cls_parser,
                self._functions_parser,
            )
            self._contract.set_functions(functions)
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing params {e}")
        self._functions_no_params = []

    def _analyze_params_element(
        self,
        Cls: type[_ElemT],
        Cls_parser: type[_ElemParserT],
        element_parser: _ElemParserT,
        explored_reference_id: set[int],
        parser: list[_ElemParserT],
        all_elements: dict[str, _ElemT],
    ) -> None:
        elem = Cls(self._contract.compilation_unit)
        elem.set_contract(self._contract)
        underlying_function = element_parser.underlying_function
        # TopLevel function are not analyzed here
        assert isinstance(underlying_function, FunctionContract)
        elem.set_contract_declarer(underlying_function.contract_declarer)
        elem.set_offset(
            element_parser.function_not_parsed.src,
            self._contract.compilation_unit,
        )

        elem_parser = Cls_parser(
            elem, element_parser.function_not_parsed, self, self.slither_parser
        )
        reference_id = element_parser.underlying_function.id
        # A missing (or 0) id is never deduplicated
        if reference_id is not None and reference_id != 0:
            if reference_id in explored_reference_id:
                # Already added from other fathers
                return
            explored_reference_id.add(reference_id)
        elem_parser.analyze_params()
        if isinstance(elem, Modifier):
            self._contract.compilation_unit.add_modifier(elem)
        else:
            self._contract.compilation_unit.add_function(elem)

        self._slither_parser.add_function_or_modifier_parser(elem_parser)

        all_elements[elem.canonical_name] = elem
        parser.append(elem_parser)

    def _analyze_params_elements(
        self,
        elements_no_params: Sequence[_ElemParserT],
        getter: Callable[["ContractSolc"], Sequence[_ElemParserT]],
        getter_available: Callable[[Contract], list[FunctionContract]],
        Cls: type[_ElemT],
        Cls_parser: type[_ElemParserT],
        parser: list[_ElemParserT],
    ) -> dict[str, _ElemT]:
        """
        Analyze the parameters of the given elements (Function or Modifier).
        The function iterates over the inheritance to create an instance or inherited elements (Function or Modifier)
        If the element is shadowed, set is_shadowed to True

        :param elements_no_params: list of elements to analyzer
        :param getter: fun x
        :param getter_available: fun x
        :param Cls: Class to create for collision
        :return:
        """
        all_elements: dict[str, _ElemT] = {}

        explored_reference_id: set[int] = set()
        try:
            for father in self._contract.inheritance:
                father_parser = self._slither_parser.underlying_contract_to_parser[father]
                for element_parser in getter(father_parser):
                    self._analyze_params_element(
                        Cls, Cls_parser, element_parser, explored_reference_id, parser, all_elements
                    )

            accessible_elements = self._contract.available_elements_from_inheritances(
                all_elements, getter_available
            )

            for element_parser in elements_no_params:
                element_parser.analyze_params()

            for element_parser in elements_no_params:
                element = element_parser.underlying_function
                # The contract's own functions (modifiers) are FunctionContract (Modifier)
                assert isinstance(element, Cls)
                accessible_elements[element.full_name] = element
                all_elements[element.canonical_name] = element

            for element in all_elements.values():
                if accessible_elements[element.full_name] != all_elements[element.canonical_name]:
                    element.is_shadowed = True
                    accessible_elements[element.full_name].shadows = True
        except (VariableNotFound, KeyError) as e:
            source_mapping = self._contract.source_mapping
            assert source_mapping is not None
            self.log_incorrect_parsing(f"Missing params {e} {source_mapping.to_detailed_str()}")
        return all_elements

    def analyze_constant_state_variables(self) -> None:
        for var_parser in self._variables_parser:
            if var_parser.underlying_variable.is_constant:
                # can't parse constant expression based on function calls
                try:
                    var_parser.analyze(self)
                except (VariableNotFound, KeyError) as e:
                    LOGGER.error(e)

    def analyze_state_variables(self) -> None:
        try:
            for var_parser in self._variables_parser:
                var_parser.analyze(self)
            return
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing state variable {e}")

    def _inherits_using_for(self) -> bool:
        """`using A for B` applies to derived contracts only before Solidity 0.7.0"""
        version = self.compilation_unit.solc_version
        if not version:
            return False
        major, minor = (int(part) for part in version.split(".")[:2])
        return (major, minor) < (0, 7)

    def _inherit_using_for(self) -> None:
        using_for = self._contract.using_for
        for father in self._contract.inheritance:
            for type_name, targets in father.using_for.items():
                current = using_for.setdefault(type_name, [])
                current.extend(t for t in targets if t not in current)

    def analyze_using_for(self) -> None:
        try:
            if self._inherits_using_for():
                self._inherit_using_for()
            for using_for in self._usingForNotParsed:
                type_name: USING_FOR_KEY = "*"
                if using_for.type_name is not None:
                    type_name = parse_type(using_for.type_name, self)
                if type_name not in self._contract.using_for:
                    self._contract.using_for[type_name] = []

                if using_for.library_name is not None:
                    library = parse_type(using_for.library_name, self)
                    # A library name always resolves to the library's contract type
                    assert isinstance(library, UserDefinedType)
                    self._contract.using_for[type_name].append(library)
                else:
                    # We have a list of functions. A function can be topLevel or a library function
                    self._analyze_function_list(using_for.function_list, type_name)
            self._usingForNotParsed = []
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing using for {e}")

    def _analyze_function_list(
        self, function_list: list[n.UsingForFunction], type_name: USING_FOR_KEY
    ) -> None:
        for f in function_list:
            # User defined operators can only be attached by file level using for directives
            if f.function is None:
                continue
            full_name_split = f.function.name.split(".")
            if len(full_name_split) == 1:
                # Top level function
                function_name = full_name_split[0]
                self._analyze_top_level_function(function_name, type_name)
            elif len(full_name_split) == 2:
                # It can be a top level function behind an aliased import
                # or a library function
                first_part = full_name_split[0]
                function_name = full_name_split[1]
                self._check_aliased_import(first_part, function_name, type_name)
            else:
                # MyImport.MyLib.a we don't care of the alias
                library_name = full_name_split[1]
                function_name = full_name_split[2]
                self._analyze_library_function(library_name, function_name, type_name)

    def _check_aliased_import(
        self, first_part: str, function_name: str, type_name: USING_FOR_KEY
    ) -> None:
        # We check if the first part appear as alias for an import
        # if it is then function_name must be a top level function
        # otherwise it's a library function
        for i in self._contract.file_scope.imports:
            if i.alias == first_part:
                self._analyze_top_level_function(function_name, type_name)
                return
        self._analyze_library_function(first_part, function_name, type_name)

    def _analyze_top_level_function(self, function_name: str, type_name: USING_FOR_KEY) -> None:
        for tl_function in self.compilation_unit.functions_top_level:
            if tl_function.name == function_name:
                self._contract.using_for[type_name].append(tl_function)

    def _analyze_library_function(
        self, library_name: str, function_name: str, type_name: USING_FOR_KEY
    ) -> None:
        # Get the library function
        found = False
        for c in self.compilation_unit.contracts:
            if found:
                break
            if c.name == library_name:
                for f in c.functions:
                    if f.name == function_name:
                        self._contract.using_for[type_name].append(f)
                        found = True
                        break
        if not found:
            self.log_incorrect_parsing(
                f"Contract level using for: Library {library_name} - function {function_name} not found"
            )

    def analyze_enums(self) -> None:
        try:
            for father in self._contract.inheritance:
                self._contract.enums_as_dict.update(father.enums_as_dict)

            for enum in self._enumsNotParsed:
                # for enum, we can parse and analyze it
                # at the same time
                self._analyze_enum(enum)
            self._enumsNotParsed = []
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing enum {e}")

    def _analyze_enum(
        self,
        enum: n.EnumDefinition,
    ) -> None:
        # Enum can be parsed in one pass
        name = enum.name
        canonicalName = enum.canonical_name
        if canonicalName is None:
            canonicalName = self._contract.name + "." + name
        values = [value.name for value in enum.members]

        new_enum = EnumContract(name, canonicalName, values)
        new_enum.set_contract(self._contract)
        new_enum.set_offset(enum.src, self._contract.compilation_unit)
        self._contract.enums_as_dict[canonicalName] = new_enum

    def _analyze_struct(self, struct: StructureContractSolc) -> None:
        struct.analyze()

    def analyze_structs(self) -> None:
        try:
            for struct in self._structures_parser:
                self._analyze_struct(struct)
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing struct {e}")

    def analyze_custom_errors(self) -> None:
        for custom_error in self._custom_errors_parser:
            custom_error.analyze_params()

    def analyze_events(self) -> None:
        try:
            for father in self._contract.inheritance_reverse:
                self._contract.events_as_dict.update(father.events_as_dict)

            for event_to_parse in self._eventsNotParsed:
                event = EventContract()
                event.set_contract(self._contract)
                event.set_offset(event_to_parse.src, self._contract.compilation_unit)

                event_parser = EventContractSolc(event, event_to_parse, self)
                event_parser.analyze()
                self._contract.events_as_dict[event.full_name] = event
        except (VariableNotFound, KeyError) as e:
            self.log_incorrect_parsing(f"Missing event {e}")

        self._eventsNotParsed = []

    # endregion
    ###################################################################################
    ###################################################################################
    # region Internal
    ###################################################################################
    ###################################################################################

    def delete_content(self) -> None:
        """
        Remove everything not parsed from the contract
        This is used only if something went wrong with the inheritance parsing
        :return:
        """
        self._functionsNotParsed = []
        self._modifiersNotParsed = []
        self._functions_no_params = []
        self._modifiers_no_params = []
        self._eventsNotParsed = []
        self._variablesNotParsed = []
        self._enumsNotParsed = []
        self._structuresNotParsed = []
        self._usingForNotParsed = []
        self._customErrorsNotParsed = []

    def _handle_comment(self, documentation: str | None) -> None:
        """
        Save the contract comment in self.comments
        And handle custom slither comments
        """
        if documentation is None:
            return
        self._contract.comments = documentation

        # Look for custom comments
        candidates = documentation.replace("\n", ",").split(",")

        for candidate in candidates:
            if "@custom:security isDelegatecallProxy" in candidate:
                self._contract.is_upgradeable_proxy = True
            if "@custom:security isUpgradeable" in candidate:
                self._contract.is_upgradeable = True

            version_name = re.search(r"@custom:version name=([\w-]+)", candidate)
            if version_name:
                self._contract.upgradeable_version = version_name.group(1)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Built in definitions
    ###################################################################################
    ###################################################################################

    def __hash__(self) -> int:
        return self._contract.id

    # endregion
