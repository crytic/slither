"""Build a Slither compilation unit from SlithIR text, without a compiler or an AST.

Stages: Solidity/Vyper source -> (compiler AST, solc_parsing) -> SlithIR -> analyses. This module
enters the pipeline at the SlithIR stage: it creates the contracts, state variables, functions,
CFG nodes and operations the text describes, then runs the same SSA construction and analyses
(dominators, read/write sets, data dependency) as the solc frontend. Objects get source
mappings into the SlithIR text, so detector results point at its lines.
"""

from pathlib import Path

from crytic_compile.compiler.compiler import CompilerVersion
from crytic_compile.utils.naming import Filename

from slither.core.declarations.visibility import ContractKind, Visibility
from slither.core.variables.data_location import DataLocation
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, Function, FunctionContract, Modifier
from slither.core.declarations.bound import bind
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.custom_error_contract import CustomErrorContract
from slither.core.declarations.custom_error_top_level import CustomErrorTopLevel
from slither.core.declarations.enum_contract import EnumContract
from slither.core.declarations.enum_top_level import EnumTopLevel
from slither.core.declarations.event import Event
from slither.core.declarations.event_contract import EventContract
from slither.core.declarations.event_top_level import EventTopLevel
from slither.core.declarations.function import FunctionLanguage, FunctionType as FunctionKind
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.declarations.pragma_directive import Pragma
from slither.core.declarations.using_for_top_level import UsingForTopLevel
from slither.core.declarations.structure import Structure
from slither.core.declarations.structure_contract import StructureContract
from slither.core.declarations.structure_top_level import StructureTopLevel
from slither.core.dominators.utils import compute_dominance_frontier, compute_dominators
from slither.core.scope.scope import FileScope
from slither.core.slither_core import SlitherCore
from slither.core.expressions.expression import Expression
from slither.core.expressions.literal import Literal
from slither.core.expressions.type_conversion import TypeConversion as TypeConversionExpression
from slither.core.solidity_types import ElementaryType, UserDefinedType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.type_alias import TypeAliasContract, TypeAliasTopLevel
from slither.core.source_mapping.source_mapping import Source, SourceMapping
from slither.core.variables.event_variable import EventVariable
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.local_variable_init_from_tuple import LocalVariableInitFromTuple
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.structure_variable import StructureVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.slithir.text.function_builder import FunctionBodyBuilder, StateSSATable
from slither.slithir.text.parser import NO_LOCATION, parse_text
from slither.slithir.text.parser import parse_function_ref
from slither.slithir.text.printer import FOREIGN_SEPARATOR, implied_location
from slither.slithir.text.symbols import IRTextBuildError, SymbolTable
from slither.slithir.text.syntax import (
    AliasSyntax,
    ContractSyntax,
    Declarations,
    EventSyntax,
    FileSyntax,
    FunctionRef,
    FunctionSyntax,
    StructSyntax,
    VariableDeclaration,
)

SUPPORTED_VERSION = 1
SLITHIR_EXTENSION = ".slithir"
_CONSTRUCTOR_VARIABLES = {
    FunctionKind.CONSTRUCTOR_VARIABLES,
    FunctionKind.CONSTRUCTOR_CONSTANT_VARIABLES,
}
_LANGUAGES = {"solidity": "solc", "vyper": "vyper"}


def _value_expression(value: int, variable_type: Type | None) -> Expression:
    """The initializer of a constant with a value attribute, the uint256 bits of its value
    (see printer._constant_value): `int256 constant X` with value 2**255 is type(int256).min"""
    literal = Literal(str(value), ElementaryType("uint256"))
    if variable_type is None:
        return literal
    return TypeConversionExpression(literal, variable_type)


def _share_sources(copy: Function, original: Function) -> None:
    """Give the copy of a function, its nodes and its variables the source of the original"""
    copy.source_mapping = original.source_mapping
    nodes = {node.node_id: node for node in original.nodes}
    for node in copy.nodes:
        if node.node_id in nodes:
            node.source_mapping = nodes[node.node_id].source_mapping
    variables = {variable.name: variable for variable in original.variables}
    for variable in copy.variables:
        if variable.name in variables:
            variable.source_mapping = variables[variable.name].source_mapping


class CompilationUnitBuilder:
    def __init__(self, syntax: FileSyntax, text: str, path: str, core: SlitherCore) -> None:
        if syntax.version != SUPPORTED_VERSION:
            raise IRTextBuildError(f"unsupported SlithIR text version {syntax.version}")
        if syntax.language not in _LANGUAGES:
            raise IRTextBuildError(f"unknown language {syntax.language}")
        self.syntax = syntax
        self.core = core
        version = CompilerVersion(
            _LANGUAGES[syntax.language], syntax.compiler_version, False, via_ir=syntax.via_ir
        )
        self.compilation_unit = SlitherCompilationUnit(core, None, compiler_version=version)
        self.filename = Filename(absolute=path, used=path, relative=path, short=path)
        self.file_scope = FileScope(self.filename)
        self.compilation_unit.scopes[self.filename] = self.file_scope
        core.source_code[path] = text
        self._line_starts = [0]
        for index, char in enumerate(text.encode("utf8")):
            if char == ord("\n"):
                self._line_starts.append(index + 1)
        self.symbols = SymbolTable()
        self._contract_syntax: dict[Contract, ContractSyntax] = {}
        self._bodies: list[tuple[Function, FunctionSyntax, StateSSATable]] = []
        # The bindings of inherited functions, which share the body of their declaration
        self._bindings: list[tuple[FunctionContract, FunctionSyntax]] = []
        # The id of each declaration, by canonical name: its copies share it
        self._function_ids: dict[str, int] = {}

    def source(self, line: int) -> Source:
        source = Source(self.compilation_unit)
        start = self._line_starts[line - 1]
        end = self._line_starts[line] - 1 if line < len(self._line_starts) else start
        source.start = start
        source.length = end - start
        source.end = end
        source.filename = self.filename
        source.lines = [line]
        source.starting_column = 1
        source.ending_column = end - start + 1
        return source

    def _key(self, contract: Contract, name: str) -> str:
        """The name the text uses for a member of a contract."""
        return f"{self._contract_syntax[contract].name}.{name}"

    def _locate(self, item: SourceMapping, line: int) -> None:
        item.set_offset(self.source(line), self.compilation_unit)

    ###############################################################################
    # region Declarations
    ###############################################################################

    def _declare_contracts(self) -> None:
        for index, syntax in enumerate(self.syntax.contracts):
            contract = Contract(self.compilation_unit, self.file_scope)
            contract.name = syntax.real_name or syntax.name
            contract.id = index
            contract.contract_kind = ContractKind(syntax.kind)
            contract.is_interface = syntax.kind == "interface"
            contract.is_library = syntax.kind == "library"
            contract.is_abstract = syntax.abstract
            if syntax.storage_layout is not None:
                contract.custom_storage_layout = syntax.storage_layout
            self._locate(contract, syntax.line)
            self.symbols.declare(self.symbols.contracts, syntax.name, contract, syntax.line)
            self.compilation_unit.contracts.append(contract)
            self.file_scope.contracts[contract.name] = contract
            self._contract_syntax[contract] = syntax

    def _contracts_bases_first(self) -> list[Contract]:
        return sorted(self.compilation_unit.contracts, key=lambda c: len(c.inheritance))

    def _set_inheritance(self) -> None:
        for contract, syntax in self._contract_syntax.items():
            bases = [self.symbols.contract(name, syntax.line) for name in syntax.bases]
            linearized = bases
            if syntax.linearized is not None:
                linearized = [self.symbols.contract(n, syntax.line) for n in syntax.linearized]
            called = [
                self.symbols.contract(n, syntax.line) for n in syntax.base_constructors_called
            ]
            contract.set_inheritance(linearized, bases, called)

    def _declare_types(self) -> None:
        """Structures, enums and aliases: the names types can refer to."""
        for alias in self.syntax.declarations.aliases:
            underlying = self._elementary(alias)
            name = alias.real_name or alias.name
            top_alias = TypeAliasTopLevel(underlying, name, self.file_scope)
            self._locate(top_alias, alias.line)
            self.symbols.declare(self.symbols.aliases, alias.name, top_alias, alias.line)
            self.compilation_unit.type_aliases[name] = top_alias
            self.file_scope.type_aliases[name] = top_alias
        self._declare_top_level_structs_and_enums(self.syntax.declarations)
        for contract in self._contracts_bases_first():
            self._declare_contract_types(contract, self._contract_syntax[contract].declarations)

    def _elementary(self, alias: AliasSyntax) -> ElementaryType:
        underlying = self.symbols.solidity_type(alias.underlying)
        if not isinstance(underlying, ElementaryType):
            raise IRTextBuildError(f"alias {alias.name} must be of an elementary type", alias.line)
        return underlying

    def _declare_top_level_structs_and_enums(self, declarations: Declarations) -> None:
        for struct in declarations.structs:
            structure = StructureTopLevel(self.compilation_unit, self.file_scope)
            self._init_structure(structure, struct, struct.name)
            structure.canonical_name = structure.name
            self.compilation_unit.structures_top_level.append(structure)
            self.file_scope.structures[structure.name] = structure
        for enum in declarations.enums:
            name = enum.real_name or enum.name
            top_enum = EnumTopLevel(name, name, enum.values, self.file_scope)
            self._locate(top_enum, enum.line)
            self.symbols.declare(self.symbols.enums, enum.name, top_enum, enum.line)
            self.compilation_unit.enums_top_level.append(top_enum)
            self.file_scope.enums[name] = top_enum

    def _init_structure(self, structure: Structure, syntax: StructSyntax, key: str) -> None:
        structure.name = syntax.real_name or syntax.name
        structure.canonical_name = key
        self._locate(structure, syntax.line)
        self.symbols.declare(self.symbols.structures, key, structure, syntax.line)

    def _declare_contract_types(self, contract: Contract, declarations: Declarations) -> None:
        for father in contract.inheritance_reverse:
            contract.type_aliases_as_dict.update(father.type_aliases_as_dict)
            contract.structures_as_dict.update(father.structures_as_dict)
            contract.enums_as_dict.update(father.enums_as_dict)
        for alias in declarations.aliases:
            key = self._key(contract, alias.name)
            contract_alias = TypeAliasContract(self._elementary(alias), alias.name, contract)
            self._locate(contract_alias, alias.line)
            self.symbols.declare(self.symbols.aliases, key, contract_alias, alias.line)
            contract.type_aliases_as_dict[alias.name] = contract_alias
        for struct in declarations.structs:
            structure = StructureContract(self.compilation_unit)
            structure.set_contract(contract)
            self._init_structure(structure, struct, self._key(contract, struct.name))
            structure.canonical_name = f"{contract.name}.{struct.name}"
            contract.structures_as_dict[struct.name] = structure
        for enum in declarations.enums:
            key = self._key(contract, enum.name)
            contract_enum = EnumContract(enum.name, f"{contract.name}.{enum.name}", enum.values)
            contract_enum.set_contract(contract)
            self._locate(contract_enum, enum.line)
            self.symbols.declare(self.symbols.enums, key, contract_enum, enum.line)
            contract.enums_as_dict[contract_enum.canonical_name] = contract_enum

    def _fill_structure(self, structure: Structure, syntax: StructSyntax) -> None:
        for field in syntax.fields:
            variable = StructureVariable()
            variable.name = field.name
            variable.set_type(self.symbols.solidity_type(field.type))
            variable.set_structure(structure)
            self._locate(variable, field.line)
            structure.elems[field.name] = variable
            structure.add_elem_in_order(field.name)

    def _fill_types(self) -> None:
        for struct in self.syntax.declarations.structs:
            self._fill_structure(self.symbols.structures[struct.name], struct)
        for contract, syntax in self._contract_syntax.items():
            for struct in syntax.declarations.structs:
                key = self._key(contract, struct.name)
                self._fill_structure(self.symbols.structures[key], struct)

    def _language(self, syntax: FunctionSyntax | None) -> str:
        """The language that decides implied locations (see printer.implied_location)."""
        if syntax is not None and syntax.language is not None:
            return syntax.language
        return "solidity" if self.compilation_unit.is_solidity else "vyper"

    def _local_variable(self, declaration: VariableDeclaration, language: str) -> LocalVariable:
        variable = LocalVariable()
        if declaration.from_tuple:
            variable = LocalVariableInitFromTuple()
            if declaration.tuple_index is not None:
                variable.tuple_index = declaration.tuple_index
        variable.name = declaration.name
        variable.set_type(self.symbols.solidity_type(declaration.type))
        location = declaration.location
        if location is None:
            location = implied_location(variable.type, language)
        if location is not None and location != NO_LOCATION:
            variable.set_location(DataLocation(location))
        self._locate(variable, declaration.line)
        return variable

    def _event(self, event: Event, syntax: EventSyntax) -> None:
        event.name = syntax.name
        event.anonymous = syntax.anonymous
        self._locate(event, syntax.line)
        for param in syntax.params:
            elem = EventVariable()
            elem.name = param.name
            elem.set_type(self.symbols.solidity_type(param.type))
            elem.indexed = param.indexed
            self._locate(elem, param.line)
            event.elems.append(elem)

    def _error(
        self, error: CustomError, name: str, params: list[VariableDeclaration], line: int
    ) -> None:
        error.name = name
        self._locate(error, line)
        for param in params:
            error.add_parameters(self._local_variable(param, "solidity"))
        error.set_solidity_sig()

    def _declare_events_and_errors(self) -> None:
        top = self.syntax.declarations
        for event_syntax in top.events:
            top_event = EventTopLevel(self.file_scope)
            self._event(top_event, event_syntax)
            self.symbols.events.setdefault(event_syntax.name, []).append(top_event)
            self.compilation_unit.events_top_level.append(top_event)
            self.file_scope.events.add(top_event)
        for error_syntax in top.errors:
            top_error = CustomErrorTopLevel(self.compilation_unit, self.file_scope)
            self._error(top_error, error_syntax.name, error_syntax.params, error_syntax.line)
            self.symbols.errors.setdefault(error_syntax.name, []).append(top_error)
            self.compilation_unit.custom_errors.append(top_error)
            self.file_scope.custom_errors.add(top_error)
        for contract in self._contracts_bases_first():
            self._declare_contract_events_and_errors(contract, self._contract_syntax[contract])

    def _declare_contract_events_and_errors(
        self, contract: Contract, syntax: ContractSyntax
    ) -> None:
        # The bases of a Vyper module are the modules it includes, whose events it does not
        # declare
        fathers = contract.inheritance_reverse if self.compilation_unit.is_solidity else []
        for father in fathers:
            contract.events_as_dict.update(father.events_as_dict)
            contract.custom_errors_as_dict.update(father.custom_errors_as_dict)
        for event_syntax in syntax.declarations.events:
            event = EventContract()
            event.set_contract(contract)
            self._event(event, event_syntax)
            key = self._key(contract, event_syntax.name)
            self.symbols.events.setdefault(key, []).append(event)
            contract.events_as_dict[event.full_name] = event
        for error_syntax in syntax.declarations.errors:
            error = CustomErrorContract(self.compilation_unit)
            error.set_contract(contract)
            self._error(error, error_syntax.name, error_syntax.params, error_syntax.line)
            key = self._key(contract, error_syntax.name)
            self.symbols.errors.setdefault(key, []).append(error)
            contract.custom_errors_as_dict[error.name] = error

    def _declare_variables(self) -> None:
        for constant in self.syntax.constants:
            variable = TopLevelVariable(self.file_scope)
            name = constant.real_name or constant.name
            variable.name = name
            variable.set_type(self.symbols.solidity_type(constant.type))
            variable.is_constant = True
            if constant.value is not None:
                variable.expression = _value_expression(constant.value, variable.type)
            self._locate(variable, constant.line)
            self.symbols.declare(
                self.symbols.top_level_variables, constant.name, variable, constant.line
            )
            self.compilation_unit.variables_top_level.append(variable)
            self.file_scope.variables[name] = variable
        for contract in self._contracts_bases_first():
            syntax = self._contract_syntax[contract]
            self._declare_state_variables(contract, syntax)
            if syntax.storage is not None:
                storage = [self._storage_variable(name, syntax.line) for name in syntax.storage]
                contract.add_state_variables_ordered(storage)

    def _storage_variable(self, name: str, line: int) -> StateVariable:
        if name not in self.symbols.state_variables:
            raise IRTextBuildError(f"unknown state variable @{name}", line)
        return self.symbols.state_variables[name]

    def _declare_state_variables(self, contract: Contract, syntax: ContractSyntax) -> None:
        for father in contract.inheritance_reverse:
            contract.variables_as_dict.update(
                {
                    name: v
                    for name, v in father.variables_as_dict.items()
                    if v.visibility != "private"
                }
            )
            # A Vyper module allocates the storage of the modules it initializes only, which
            # the text lists (see ContractSyntax.storage)
            if self.compilation_unit.is_solidity:
                contract.add_state_variables_ordered(
                    [
                        v
                        for v in father.state_variables_ordered
                        if v not in contract.state_variables_ordered
                    ]
                )
        for declaration in syntax.state_variables:
            variable = StateVariable()
            variable.name = declaration.name
            variable.set_contract(contract)
            variable.set_type(self.symbols.solidity_type(declaration.type))
            variable.visibility = Visibility(declaration.visibility)
            variable.is_constant = "constant" in declaration.flags
            if declaration.value is not None:
                variable.expression = _value_expression(declaration.value, variable.type)
            variable.is_immutable = "immutable" in declaration.flags
            # Vyper state variables have no location unless they are transient
            default_location = "default" if self.compilation_unit.is_solidity else None
            location = declaration.location or default_location
            if location is not None:
                variable.set_location(DataLocation(location))
            self._locate(variable, declaration.line)
            key = self._key(contract, declaration.name)
            self.symbols.declare(self.symbols.state_variables, key, variable, declaration.line)
            contract.variables_as_dict[declaration.name] = variable
            if syntax.storage is None:
                contract.add_state_variables_ordered([variable])

    # endregion
    ###############################################################################
    # region Functions
    ###############################################################################

    def _function_signature(self, function: Function, syntax: FunctionSyntax) -> None:
        function.name = syntax.name
        if syntax.visibility is not None:
            function.set_visibility(Visibility(syntax.visibility))
        function.view = "view" in syntax.flags
        function.pure = "pure" in syntax.flags
        function.payable = "payable" in syntax.flags
        function.is_virtual = "virtual" in syntax.flags
        function.is_shadowed = "shadowed" in syntax.flags
        function.shadows = "shadows" in syntax.flags
        function.is_implemented = "unimplemented" not in syntax.flags
        function.is_implicit_constructor = "implicit" in syntax.flags
        kind = _function_kind(syntax)
        if kind is not None:
            function.function_type = kind
        function.function_language = _function_language(syntax)
        function.internal_scope = list(syntax.internal_scope)
        self._locate(function, syntax.line)
        roles = [(d, "parameter") for d in syntax.parameters]
        roles += [(d, "return") for d in syntax.returns] + [(d, "local") for d in syntax.variables]
        language = self._language(syntax)
        for declaration, role in roles:
            variable = self._local_variable(declaration, language)
            variable.set_function(function)
            if role == "parameter":
                function.add_parameters(variable)
            elif role == "return":
                function.add_return(variable)
                if function.function_language is FunctionLanguage.Vyper:
                    # The Vyper frontend does not list return values (they have no name)
                    continue
            if function.function_language is FunctionLanguage.Yul and role != "local":
                # The Yul frontend lists no variable of a Yul function
                continue
            # Like the solc frontend, unnamed variables share the "" key
            function.variables_as_dict[variable.name or ""] = variable

    def _declare_contract_functions(
        self, contract: Contract, syntax: ContractSyntax
    ) -> list[FunctionContract | FunctionSyntax]:
        """Declare the functions and modifiers the contract declares; an inherited one (with
        a declarer) stays its syntax, bound once every contract declared its own."""
        entries: list[FunctionContract | FunctionSyntax] = []
        state_ssa: StateSSATable = {}
        for function_syntax in syntax.declarations.functions:
            if function_syntax.visibility is None:
                raise IRTextBuildError(
                    f"{syntax.name}.{function_syntax.name} needs a visibility", function_syntax.line
                )
            declarer = function_syntax.declarer or syntax.name
            # The Solidity frontend binds an inherited function to its declaration's body; the
            # Vyper frontend builds a copy
            if declarer != syntax.name and self.syntax.language == "solidity":
                entries.append(function_syntax)
                continue
            is_modifier = function_syntax.keyword == "modifier"
            function = (
                Modifier(self.compilation_unit)
                if is_modifier
                else FunctionContract(self.compilation_unit)
            )
            function.set_contract(contract)
            function.set_contract_declarer(self.symbols.contract(declarer, function_syntax.line))
            self._function_signature(function, function_syntax)
            # Like the AST ids of solc: the bindings of a declaration share its id, which binds
            # a declaration to its binding in a contract (dispatch.bound_in)
            key = function.canonical_name
            function.id = self._function_ids.setdefault(key, len(self._function_ids) + 1)
            self._bodies.append((function, function_syntax, state_ssa))
            entries.append(function)
        return entries

    def _bind_function(self, contract: Contract, syntax: FunctionSyntax) -> FunctionContract:
        """The binding in contract of the function or modifier syntax names in its declarer"""
        assert syntax.declarer is not None
        declarer = self.symbols.contract(syntax.declarer, syntax.line)
        declared = [f for f in declarer.functions_and_modifiers_declared if f.name == syntax.name]
        probe = FunctionContract(self.compilation_unit)
        probe.set_contract(contract)
        probe.set_contract_declarer(declarer)
        probe.name = syntax.name
        probe.internal_scope = list(syntax.internal_scope)
        for declaration in syntax.parameters:
            probe.add_parameters(self._local_variable(declaration, self._language(syntax)))
        found = [f for f in declared if f.canonical_name == probe.canonical_name]
        if not found:
            raise IRTextBuildError(f"{probe.canonical_name} is not declared", syntax.line)
        binding = bind(found[0], contract)
        binding.is_shadowed = "shadowed" in syntax.flags
        binding.shadows = "shadows" in syntax.flags
        self._bindings.append((binding, syntax))
        return binding

    def _set_contract_functions(
        self, contract: Contract, entries: list[FunctionContract | FunctionSyntax]
    ) -> None:
        functions: dict[str, FunctionContract] = {}
        modifiers: dict[str, Modifier] = {}
        for entry in entries:
            function = entry if isinstance(entry, FunctionContract) else None
            if function is None:
                assert isinstance(entry, FunctionSyntax)
                function = self._bind_function(contract, entry)
            key = function.canonical_name
            if key in functions or key in modifiers:
                line = entry.line if isinstance(entry, FunctionSyntax) else 0
                raise IRTextBuildError(f"{key} is declared twice", line)
            if isinstance(function, Modifier):
                modifiers[key] = function
                self.compilation_unit.add_modifier(function)
            else:
                functions[key] = function
                # Like Contract.add_constructor_variables, which does not register them
                if function.function_type not in _CONSTRUCTOR_VARIABLES:
                    self.compilation_unit.add_function(function)
        contract.set_functions(functions)
        contract.set_modifiers(modifiers)

    def _declare_functions(self) -> None:
        declared = {
            contract: self._declare_contract_functions(contract, syntax)
            for contract, syntax in self._contract_syntax.items()
        }
        # A contract binds the functions of its bases once these are set
        for contract in sorted(declared, key=lambda c: len(c.inheritance)):
            self._set_contract_functions(contract, declared[contract])
        for function_syntax in self.syntax.declarations.functions:
            function = FunctionTopLevel(self.compilation_unit, self.file_scope)
            self._function_signature(function, function_syntax)
            self.symbols.top_level_functions.append(function)
            self.compilation_unit.add_function(function)
            if "unlisted" not in function_syntax.flags:
                self.compilation_unit.functions_top_level.append(function)
                self.file_scope.functions.add(function)
            self._bodies.append((function, function_syntax, {}))

    def _prepare_body(self, builder: FunctionBodyBuilder) -> None:
        """Declare the locals of a function and create its nodes and modifier calls."""
        for name, variable in builder.function.variables_as_dict.items():
            builder.locals[name] = variable
        # Yul functions do not list their parameters and return variables
        for variable in [*builder.function.parameters, *builder.function.returns]:
            if variable.name is not None:
                builder.locals.setdefault(variable.name, variable)
        for declaration in builder.syntax.unlisted_variables:
            variable = self._local_variable(declaration, self._language(builder.syntax))
            variable.set_function(builder.function)
            # A local of another function, named after it in the text: %"C.g(uint256)::x";
            # a local sharing its name with another: %"i::2" (printer._local_text_names)
            owner, separator, rest = declaration.name.rpartition(")" + FOREIGN_SEPARATOR)
            if separator:
                variable.name = rest.split(FOREIGN_SEPARATOR)[0]
                ref = parse_function_ref(owner + ")", declaration.line)
                variable.set_function(self.symbols.function(ref))
            else:
                variable.name = declaration.name.split(FOREIGN_SEPARATOR)[0]
            builder.locals[declaration.name] = variable
        builder.create_nodes()
        builder.build_modifier_statements()

    def _check_no_ssa_sections(self) -> None:
        for function, syntax, _ in self._bodies:
            if _has_ssa_section(syntax):
                raise IRTextBuildError(
                    f"{function.name} has SSA code: add ssa to the slithir.module attributes",
                    syntax.line,
                )

    def _build_bodies(self) -> None:
        """Build every function body, and its SSA form if the text holds it."""
        builders = [
            FunctionBodyBuilder(self.symbols, function, syntax, state_ssa, self.source)
            for function, syntax, state_ssa in self._bodies
        ]
        for builder in builders:
            self._prepare_body(builder)
        for builder in builders:
            builder.build_irs(ssa=False)
        if not self.syntax.ssa:
            self._check_no_ssa_sections()
        if self.syntax.ssa:
            for builder in builders:
                builder.build_irs(ssa=True)
                builder.build_ssa_signature()

    # endregion
    ###############################################################################
    # region Passes (slither.pipeline.IR_TEXT_PIPELINE)
    ###############################################################################

    def _functions_with_ir(self) -> list[Function]:
        compilation_unit = self.compilation_unit
        # The state variable initializers are not functions of the unit (see _declare_functions)
        functions = compilation_unit.functions_and_modifiers + [
            f
            for contract in compilation_unit.contracts
            for f in contract.functions_declared
            if f.function_type in _CONSTRUCTOR_VARIABLES
        ]
        return functions

    def build_ssa(self) -> None:
        """The SSA as written, with its dominators, or built from the IR"""
        from slither.slithir.utils.ssa import add_ssa_ir_to_contracts

        compilation_unit = self.compilation_unit
        if self.syntax.ssa:
            for function in self._functions_with_ir():
                compute_dominators(function.nodes)
                compute_dominance_frontier(function.nodes)
            return
        add_ssa_ir_to_contracts(compilation_unit.contracts)
        for function in compilation_unit.functions_top_level:
            function.generate_slithir_ssa({})

    # endregion

    def _link_overrides(self) -> None:
        """The base functions each function overrides, and the functions overriding each"""
        linked = [(f, syntax) for f, syntax, _ in self._bodies] + self._bindings
        for function, syntax in linked:
            for ref in syntax.overrides:
                base = self.symbols.function(ref)
                assert isinstance(function, FunctionContract) and isinstance(base, FunctionContract)
                function.overrides.append(base)
                base.overridden_by.append(function)

    def _set_fully_implemented(self) -> None:
        """solc's fullyImplemented: the contract implements every function it has (an
        interface never does)"""
        for contract in self.compilation_unit.contracts:
            functions = [f for f in contract.functions + contract.modifiers if not f.is_shadowed]
            contract.is_fully_implemented = not contract.is_interface and all(
                f.is_implemented for f in functions
            )

    def _declare_directives(self) -> None:
        """The pragma directives and the top level using for directives"""
        for syntax in self.syntax.pragmas:
            pragma = Pragma(list(syntax.literals), self.file_scope)
            self._locate(pragma, syntax.line)
            self.file_scope.pragmas.add(pragma)
            self.compilation_unit.pragma_directives.append(pragma)
        for using in self.syntax.usings:
            directive = UsingForTopLevel(self.file_scope)
            self._locate(directive, using.line)
            for_type: Type | str = (
                "*" if using.for_type is None else self.symbols.solidity_type(using.for_type)
            )
            directive.using_for[for_type] = [
                self._using_target(t, using.line) for t in using.targets
            ]
            self.file_scope.using_for_directives.add(directive)
            self.compilation_unit.using_for_top_level.append(directive)

    def _using_target(
        self, target: "tuple[str, str] | FunctionRef", line: int
    ) -> UserDefinedType | Function:
        if isinstance(target, FunctionRef):
            return self.symbols.function(target)
        return UserDefinedType(self.symbols.contract(target[1], line))

    def _share_inherited_sources(self) -> None:
        """The copy of an inherited function is the declaration's code: it maps to the source of
        the declaring contract's function, as when compiled (each copy is printed in the text
        with the contract inheriting it)."""
        for contract in self.compilation_unit.contracts:
            for function in contract.functions_and_modifiers_with_body:
                declarer = function.contract_declarer
                if declarer is contract:
                    continue
                declared = {f.full_name: f for f in declarer.functions_and_modifiers_declared}
                original = declared.get(function.full_name)
                if original is not None:
                    _share_sources(function, original)

    def build(self) -> SlitherCompilationUnit:
        from slither.pipeline import IR_TEXT_PIPELINE, run_pipeline

        run_pipeline(IR_TEXT_PIPELINE, [self])
        self.core.add_compilation_unit(self.compilation_unit)
        return self.compilation_unit

    def declare(self) -> None:
        """The declarations of the text, before the function bodies"""
        self._declare_contracts()
        self._set_inheritance()
        self._declare_types()
        self._fill_types()
        self._declare_events_and_errors()
        self._declare_variables()
        self._declare_functions()
        self._declare_directives()
        self._link_overrides()
        self._set_fully_implemented()

    def build_ir(self) -> None:
        """The CFGs and IR of the function bodies, then their read/write and call sets"""
        self._build_bodies()
        self._share_inherited_sources()
        for function in self._functions_with_ir():
            function.generate_slithir_and_analyze()


def _has_ssa_section(syntax: FunctionSyntax) -> bool:
    return syntax.ssa_parameters is not None or any(n.irs_ssa is not None for n in syntax.nodes)


def _function_kind(syntax: FunctionSyntax) -> FunctionKind | None:
    if syntax.kind is None:
        return FunctionKind.NORMAL
    if syntax.kind == "none":
        return None
    if syntax.kind.upper() not in FunctionKind.__members__:
        raise IRTextBuildError(f"unknown function kind {syntax.kind}", syntax.line)
    return FunctionKind[syntax.kind.upper()]


def _function_language(syntax: FunctionSyntax) -> FunctionLanguage:
    if syntax.language is None:
        return FunctionLanguage.Solidity
    for language in FunctionLanguage:
        if language.name.lower() == syntax.language:
            return language
    raise IRTextBuildError(f"unknown function language {syntax.language}", syntax.line)


def build_compilation_unit(
    text: str, path: str = "<slithir>", core: SlitherCore | None = None
) -> SlitherCompilationUnit:
    """Build a compilation unit from SlithIR text. path names the text in source mappings."""
    syntax = parse_text(text)
    return CompilationUnitBuilder(syntax, text, path, core or SlitherCore()).build()


def load_slithir_file(path: str | Path, core: SlitherCore | None = None) -> SlitherCompilationUnit:
    path = Path(path)
    return build_compilation_unit(path.read_text(encoding="utf8"), str(path), core)
