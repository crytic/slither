from collections import Counter, defaultdict
import logging
import os
import re
import warnings
from typing import Any
from collections.abc import Callable
from pathlib import Path

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, Function
from slither.core.declarations.dispatch import DispatchSite, resolve_bound
from slither.core.declarations.function_contract import FunctionContract
from slither.core.source_mapping.source_mapping import Source
from slither.core.declarations.custom_error_top_level import CustomErrorTopLevel
from slither.core.declarations.enum_top_level import EnumTopLevel
from slither.core.declarations.event_top_level import EventTopLevel
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.declarations.import_directive import Import
from slither.core.declarations.pragma_directive import Pragma
from slither.core.declarations.structure_top_level import StructureTopLevel
from slither.core.declarations.using_for_top_level import UsingForTopLevel
from slither.core.scope.scope import FileScope
from slither.core.solidity_types import ElementaryType, TypeAliasTopLevel
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.exceptions import SlitherError, SlitherException
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.ast.load import convert_source_unit, is_compact_ast
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.declarations.contract import ContractSolc
from slither.solc_parsing.declarations.custom_error import CustomErrorSolc
from slither.solc_parsing.declarations.function import FunctionSolc
from slither.solc_parsing.declarations.event_top_level import EventTopLevelSolc
from slither.solc_parsing.declarations.structure_top_level import StructureTopLevelSolc
from slither.solc_parsing.declarations.using_for_top_level import UsingForTopLevelSolc
from slither.solc_parsing.exceptions import ParsingError, VariableNotFound
from slither.solc_parsing.resolution.binding import DeclarationTable
from slither.solc_parsing.resolution.resolver import Resolver
from slither.solc_parsing.resolution.scope_graph import ScopeGraph
from slither.solc_parsing.variables.top_level_variable import TopLevelVariableSolc

logging.basicConfig()
logger = logging.getLogger("SlitherSolcParsing")
logger.setLevel(logging.INFO)


def _add_to_file_scope(scope: FileScope, name: str, declaration: object) -> None:
    match declaration:
        case Contract():
            scope.contracts[name] = declaration
        case FunctionTopLevel():
            scope.functions.add(declaration)
        case Import():
            scope.imports.add(declaration)
        case TopLevelVariable():
            scope.variables[name] = declaration
        case EventTopLevel():
            scope.events.add(declaration)
        case StructureTopLevel():
            scope.structures[name] = declaration
        case TypeAliasTopLevel():
            scope.type_aliases[name] = declaration
        case EnumTopLevel():
            scope.enums[name] = declaration
        case CustomErrorTopLevel():
            scope.custom_errors.add(declaration)


def _describe_contracts(contracts: list[ContractSolc]) -> list[str]:
    return [
        f"{c.underlying_contract.name} ({c.underlying_contract.source_mapping})" for c in contracts
    ]


class SolidityCompilationUnit(CallerContextExpression):
    def __init__(self, compilation_unit: SlitherCompilationUnit) -> None:
        super().__init__()

        self._compilation_unit: SlitherCompilationUnit = compilation_unit

        self._contracts_by_id: dict[int, Contract] = {}
        # For top level functions, there should only be one `Function` since they can't be virtual and therefore can't be overridden.
        # Keyed by AST id, None for a function whose AST has no id
        self._functions_by_id: dict[int | None, list[Function]] = defaultdict(list)
        # The references with a dispatch site: the site, what it names, where (see
        # _bind_inherited_references)
        self._dispatched_references: list[tuple[DispatchSite, object, Source]] = []
        self._declarations = DeclarationTable()
        self._scope_graph = ScopeGraph()
        # Typed AST and file scope of each source unit, by absolute path
        self._source_units: dict[str, n.SourceUnit] = {}
        self._file_scopes: dict[str, FileScope] = {}
        # The source units loaded, in order, with their scope, until they are declared
        self._loaded: list[tuple[n.SourceUnit, FileScope]] = []

        self._is_compact_ast = False

        self._underlying_contract_to_parser: dict[Contract, ContractSolc] = {}
        self._structures_top_level_parser: list[StructureTopLevelSolc] = []
        self._custom_error_parser: list[CustomErrorSolc] = []
        self._variables_top_level_parser: list[TopLevelVariableSolc] = []
        self._functions_top_level_parser: list[FunctionSolc] = []
        self._using_for_top_level_parser: list[UsingForTopLevelSolc] = []
        self._events_top_level_parser: list[EventTopLevelSolc] = []
        self._all_functions_and_modifier_parser: list[FunctionSolc] = []

        self._top_level_contracts_counter = 0
        # Assembly blocks parsed so far, per contract (None: top level) and function name
        self._assembly_blocks: Counter[tuple[Contract | None, str]] = Counter()

    def next_assembly_index(self, contract: Contract | None, function_name: str) -> int:
        """The number of the next assembly block of the functions named function_name"""
        key = (contract, function_name)
        index = self._assembly_blocks[key]
        self._assembly_blocks[key] += 1
        return index

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._compilation_unit

    def add_function_or_modifier_parser(self, f: FunctionSolc) -> None:
        self._all_functions_and_modifier_parser.append(f)
        self._functions_by_id[f.underlying_function.id].append(f.underlying_function)

    @property
    def underlying_contract_to_parser(self) -> dict[Contract, ContractSolc]:
        return self._underlying_contract_to_parser

    @property
    def slither_parser(self) -> "SolidityCompilationUnit":
        return self

    @property
    def contracts_by_id(self) -> dict[int, Contract]:
        return self._contracts_by_id

    def add_dispatched_reference(self, site: DispatchSite, value: object, source: Source) -> None:
        self._dispatched_references.append((site, value, source))

    def _bind_inherited_references(self) -> None:
        """A reference with a dispatch site, parsed once in the body declaring it, also refers
        to what its site reaches in each contract inheriting the body."""
        contracts = self._compilation_unit.contracts
        for site, value, source in self._dispatched_references:
            for contract in contracts:
                if contract is site.declarer or site.declarer not in contract.inheritance:
                    continue
                target = resolve_bound(site, contract)
                if isinstance(value, FunctionContract) and target.function is value.function:
                    continue
                target.references.append(source)
        self._dispatched_references = []

    @property
    def functions_by_id(self) -> dict[int | None, list[Function]]:
        return self._functions_by_id

    @property
    def declarations(self) -> DeclarationTable:
        return self._declarations

    ###################################################################################
    ###################################################################################
    # region AST
    ###################################################################################
    ###################################################################################

    @property
    def is_compact_ast(self) -> bool:
        return self._is_compact_ast

    # endregion
    ###################################################################################
    ###################################################################################
    # region Parsing
    ###################################################################################
    ###################################################################################

    def _parse_enum(self, top_level_data: n.EnumDefinition, scope: FileScope) -> None:
        name = top_level_data.name
        canonicalName = top_level_data.canonical_name or name
        values = [value.name for value in top_level_data.members]

        enum = EnumTopLevel(name, canonicalName, values, scope)
        enum.set_offset(top_level_data.src, self._compilation_unit)
        self._compilation_unit.enums_top_level.append(enum)
        scope.enums[name] = enum
        self._declarations.register(top_level_data.id, enum)

    def load_source_unit(self, data_loaded: dict[str, Any], filename: str) -> None:
        """The typed AST of one source unit (slither.solc_parsing.ast), declared later by
        declare_source_units"""
        if not data_loaded:
            logger.error(
                "crytic-compile returned an empty AST. "
                "If you are trying to analyze a contract from etherscan or similar make sure it has source code available."
            )
            return

        self._is_compact_ast = is_compact_ast(data_loaded)

        if "sourcePaths" in data_loaded:
            for sourcePath in data_loaded["sourcePaths"]:
                if os.path.isfile(sourcePath):
                    self._compilation_unit.core.add_source_code(sourcePath)

        kind = data_loaded.get("nodeType" if self._is_compact_ast else "name")
        if kind == "root":
            logger.error("solc <0.4 is not supported")
            return
        if kind != "SourceUnit":
            logger.error("solc version is not supported")
            return

        source_unit = convert_source_unit(data_loaded)
        self._parse_source_unit(source_unit, filename)

        scope = self.compilation_unit.get_scope(filename)
        path = source_unit.absolute_path or filename
        self._scope_graph.add_source_unit(path, source_unit)
        self._source_units[path] = source_unit
        self._file_scopes[path] = scope
        self._loaded.append((source_unit, scope))

    def declare_source_units(self) -> None:
        """Declare the top level items of the loaded source units, then register the
        contracts by AST id"""
        for source_unit, scope in self._loaded:
            for top_level_data in source_unit.nodes:
                self._parse_top_level_item(top_level_data, scope)
        self._loaded = []
        for contract in self._underlying_contract_to_parser:
            if contract.name.startswith("SlitherInternalTopLevelContract"):
                raise SlitherError(
                    "Your codebase has a contract named 'SlitherInternalTopLevelContract'. "
                    "Please rename it, this name is reserved for Slither's internals"
                )
            self._contracts_by_id[contract.id] = contract
            self._compilation_unit.contracts.append(contract)

    def _parse_top_level_item(self, top_level_data: n.SourceUnitPart, scope: FileScope) -> None:
        match top_level_data:
            case n.PragmaDirective():
                self._parse_pragma(top_level_data, scope)
            case n.UsingForDirective():
                self._parse_using_for(top_level_data, scope)
            case n.ImportDirective():
                self._parse_import(top_level_data, scope)
            case n.VariableDeclaration():
                self._parse_variable(top_level_data, scope)
            case n.FunctionDefinition():
                self._parse_function(top_level_data, scope)
            case _:
                self._parse_top_level_definition(top_level_data, scope)

    def _parse_top_level_definition(
        self,
        top_level_data: n.ContractDefinition
        | n.StructDefinition
        | n.EnumDefinition
        | n.UserDefinedValueTypeDefinition
        | n.ErrorDefinition
        | n.EventDefinition,
        scope: FileScope,
    ) -> None:
        """Contracts, types, custom errors and events"""
        match top_level_data:
            case n.ErrorDefinition():
                self._parse_custom_error(top_level_data, scope)
            case n.EventDefinition():
                self._parse_event(top_level_data, scope)
            case n.ContractDefinition():
                self._parse_contract(top_level_data, scope)
            case n.StructDefinition():
                self._parse_struct(top_level_data, scope)
            case n.EnumDefinition():
                # Note enum don't need a complex parser, so everything is directly done
                self._parse_enum(top_level_data, scope)
            case n.UserDefinedValueTypeDefinition():
                self._parse_type_alias(top_level_data, scope)

    def _parse_pragma(self, top_level_data: n.PragmaDirective, scope: FileScope) -> None:
        pragma = Pragma(top_level_data.literals, scope)
        scope.pragmas.add(pragma)
        pragma.set_offset(top_level_data.src, self._compilation_unit)
        self._compilation_unit.pragma_directives.append(pragma)

    def _parse_contract(self, top_level_data: n.ContractDefinition, scope: FileScope) -> None:
        contract = Contract(self._compilation_unit, scope)
        contract_parser = ContractSolc(self, contract, top_level_data)
        scope.contracts[contract.name] = contract
        contract.set_offset(top_level_data.src, self._compilation_unit)
        self._declarations.register(top_level_data.id, contract)

        self._underlying_contract_to_parser[contract] = contract_parser

    def _parse_using_for(self, top_level_data: n.UsingForDirective, scope: FileScope) -> None:
        usingFor = UsingForTopLevel(scope)
        usingFor_parser = UsingForTopLevelSolc(usingFor, top_level_data, self)
        usingFor.set_offset(top_level_data.src, self._compilation_unit)
        scope.using_for_directives.add(usingFor)

        self._compilation_unit.using_for_top_level.append(usingFor)
        self._using_for_top_level_parser.append(usingFor_parser)

    def _parse_import(self, top_level_data: n.ImportDirective, scope: FileScope) -> None:
        import_directive = Import(Path(top_level_data.absolute_path), scope)
        scope.imports.add(import_directive)
        if top_level_data.unit_alias is not None:
            import_directive.alias = top_level_data.unit_alias
        foreign = [alias.foreign for alias in top_level_data.symbol_aliases]
        if all(name is not None for name in foreign):
            import_directive.symbols = [name for name in foreign if name is not None]
        import_directive.set_offset(top_level_data.src, self._compilation_unit)
        self._compilation_unit.import_directives.append(import_directive)
        self._declarations.register(top_level_data.id, import_directive)

        get_imported_scope = self.compilation_unit.get_scope(import_directive.filename)
        scope.accessible_scopes.append(get_imported_scope)

    def _parse_struct(self, top_level_data: n.StructDefinition, scope: FileScope) -> None:
        st = StructureTopLevel(self.compilation_unit, scope)
        st.set_offset(top_level_data.src, self._compilation_unit)
        st_parser = StructureTopLevelSolc(st, top_level_data, self)
        scope.structures[st.name] = st

        self._compilation_unit.structures_top_level.append(st)
        self._structures_top_level_parser.append(st_parser)
        self._declarations.register(top_level_data.id, st)

    def _parse_variable(self, top_level_data: n.VariableDeclaration, scope: FileScope) -> None:
        var = TopLevelVariable(scope)
        var_parser = TopLevelVariableSolc(var, top_level_data, self)
        var.set_offset(top_level_data.src, self._compilation_unit)

        self._compilation_unit.variables_top_level.append(var)
        self._variables_top_level_parser.append(var_parser)
        if var.name is None:
            raise ParsingError(f"Top level variable without a name at {top_level_data.src}")
        scope.variables[var.name] = var
        self._declarations.register(top_level_data.id, var)

    def _parse_function(self, top_level_data: n.FunctionDefinition, scope: FileScope) -> None:
        func = FunctionTopLevel(self._compilation_unit, scope)
        scope.functions.add(func)
        func.set_offset(top_level_data.src, self._compilation_unit)
        func_parser = FunctionSolc(func, top_level_data, None, self)

        self._compilation_unit.functions_top_level.append(func)
        self._functions_top_level_parser.append(func_parser)
        self.add_function_or_modifier_parser(func_parser)
        self._declarations.register(top_level_data.id, func)

    def _parse_custom_error(self, top_level_data: n.ErrorDefinition, scope: FileScope) -> None:
        custom_error = CustomErrorTopLevel(self._compilation_unit, scope)
        custom_error.set_offset(top_level_data.src, self._compilation_unit)

        custom_error_parser = CustomErrorSolc(custom_error, top_level_data, None, self)
        scope.custom_errors.add(custom_error)
        self._compilation_unit.custom_errors.append(custom_error)
        self._custom_error_parser.append(custom_error_parser)
        self._declarations.register(top_level_data.id, custom_error)

    def _parse_type_alias(
        self, top_level_data: n.UserDefinedValueTypeDefinition, scope: FileScope
    ) -> None:
        alias = top_level_data.name
        original_type = ElementaryType(top_level_data.underlying_type.name)

        type_alias = TypeAliasTopLevel(original_type, alias, scope)
        type_alias.set_offset(top_level_data.src, self._compilation_unit)
        self._compilation_unit.type_aliases[alias] = type_alias
        scope.type_aliases[alias] = type_alias
        self._declarations.register(top_level_data.id, type_alias)

    def _parse_event(self, top_level_data: n.EventDefinition, scope: FileScope) -> None:
        event = EventTopLevel(scope)
        event.set_offset(top_level_data.src, self._compilation_unit)

        event_parser = EventTopLevelSolc(event, top_level_data, self)
        self._events_top_level_parser.append(event_parser)
        scope.events.add(event)
        self._compilation_unit.events_top_level.append(event)
        self._declarations.register(top_level_data.id, event)

    def _parse_source_unit(self, data: n.SourceUnit, filename: str) -> None:
        # match any char for filename
        # filename can contain space, /, -, ..
        name_candidates = re.findall("=+ (.+) =+", filename)
        if name_candidates:
            assert len(name_candidates) == 1
            name = str(name_candidates[0])
        else:
            name = filename

        sourceUnit = -1  # handle old solc, or error
        if data.src is not None:
            sourceUnit_candidates = re.findall("[0-9]*:[0-9]*:([0-9]*)", data.src)
            if len(sourceUnit_candidates) == 1:
                sourceUnit = int(sourceUnit_candidates[0])
        if sourceUnit == -1:
            # if source unit is not found
            # We can still deduce it, by assigning to the last source_code added
            # This works only for crytic compile.
            # which used --combined-json ast, rather than --ast-json
            # As a result -1 is not used as index
            if self._compilation_unit.core.crytic_compile is not None:
                sourceUnit = len(self._compilation_unit.core.source_code)

        self._compilation_unit.source_units[sourceUnit] = name
        if os.path.isfile(name) and name not in self._compilation_unit.core.source_code:
            self._compilation_unit.core.add_source_code(name)
        else:
            lib_name = os.path.join("node_modules", name)
            if os.path.isfile(lib_name) and name not in self._compilation_unit.core.source_code:
                self._compilation_unit.core.add_source_code(lib_name)

    def resolve_names(self) -> None:
        """
        Bind every name of the source units to its declaration, see
        slither.solc_parsing.resolution. Run once all the source units are parsed.
        """
        resolver = Resolver(self._scope_graph, self._is_block_scoped())
        unknown = resolver.resolve(self._source_units)
        if unknown:
            message = "Unresolved references:\n" + "\n".join(unknown)
            if self._compilation_unit.core.disallow_partial:
                raise ParsingError(message)
            logger.error(message)
        for path, scope in self._file_scopes.items():
            self._add_visible_declarations(path, scope)

    def _is_block_scoped(self) -> bool:
        """Local variables are scoped by block since solc 0.5.0, by function before"""
        version = self._compilation_unit.compiler_version.version
        if version is None or version == "":
            return True
        return self._compilation_unit.solc_at_least(0, 5)

    def _add_visible_declarations(self, path: str, scope: FileScope) -> None:
        """Fill scope with the top level declarations visible in it, under their local name"""
        graph = self._scope_graph
        for name in graph.top_level_names(path):
            for declaration in graph.lookup_top_level(path, name):
                _add_to_file_scope(scope, name, self._declarations.get(declaration.id))

    # endregion
    ###################################################################################
    ###################################################################################
    # region Analyze
    ###################################################################################
    ###################################################################################

    def parse_contracts(self) -> None:
        if not self._underlying_contract_to_parser:
            logger.info(
                f"No contracts were found in {self._compilation_unit.core.filename}, check the correct compilation"
            )

        for contract_parser in self._underlying_contract_to_parser.values():
            self._resolve_inheritance(contract_parser)

        contracts = list(self._underlying_contract_to_parser.values())
        libraries = [c for c in contracts if c.underlying_contract.contract_kind == "library"]
        others = [c for c in contracts if c.underlying_contract.contract_kind != "library"]

        # Any contract can refer another contract enum without need for inheritance
        self._in_inheritance_order(contracts, ContractSolc.analyze_enums)
        # Structures, variables, modifiers and functions; then a contract can refer in its
        # variables to a structure or an event of any contract (without inheritance link)
        self._in_inheritance_order(libraries + others, self._parse_struct_var_modifiers_functions)
        self._analyze_top_level_variables()
        self._analyze_top_level_structures()
        self._analyze_top_level_events()
        self._in_inheritance_order(libraries + others, self._analyze_struct_events)
        # Then state variables, functions and modifiers
        self._in_inheritance_order(libraries + others, self._analyze_variables_modifiers_functions)
        # Top level functions and errors are also analyzed with each contract above, so that they
        # are available to the contracts' functions. A file without contracts still needs them.
        self._analyze_params_top_level_function()
        self._analyze_params_custom_error()
        self._analyze_content_top_level_function()

        self._analyze_top_level_using_for()

        self._in_inheritance_order(libraries + others, ContractSolc.analyze_using_for)
        self._bind_inherited_references()

    def _resolve_inheritance(self, contract_parser: ContractSolc) -> None:
        """Bind the bases of a contract by their AST id"""
        contract = contract_parser.underlying_contract
        by_id = self._contracts_by_id
        base_ids = (
            contract_parser.linearized_base_contracts[1:]
            + [i for i, _ in contract_parser.baseContracts]
            + contract_parser.baseConstructorContractsCalled
        )
        missing = [i for i in base_ids if i not in by_id]
        ancestors = [by_id[i] for i in contract_parser.linearized_base_contracts[1:] if i in by_id]
        fathers = []
        for i, src in contract_parser.baseContracts:
            if i in by_id:
                fathers.append(by_id[i])
                by_id[i].add_reference_from_raw_source(src, self.compilation_unit)
        father_constructors = [
            by_id[i] for i in contract_parser.baseConstructorContractsCalled if i in by_id
        ]
        contract.set_inheritance(ancestors, fathers, father_constructors)
        if missing:
            self._missing_inheritance(contract_parser, missing[0])

    def _missing_inheritance(self, contract_parser: ContractSolc, missing: int) -> None:
        contract = contract_parser.underlying_contract
        self._compilation_unit.contracts_with_missing_inheritance.add(contract)
        unique_id = contract_parser.compilation_unit.crytic_compile_compilation_unit.unique_id
        txt = f"Missing inheritance {contract} ({unique_id})\n"
        txt += f"Missing inheritance ID: {missing}\n"
        if contract.inheritance:
            txt += "Inheritance found:\n"
            for contract_inherited in contract.inheritance:
                txt += f"\t - {contract_inherited} (ID {contract_inherited.id})\n"
        contract_parser.log_incorrect_parsing(txt)
        contract_parser.set_is_analyzed(True)
        contract_parser.delete_content()

    def _in_inheritance_order(
        self, contracts: list[ContractSolc], step: Callable[[ContractSolc], None]
    ) -> None:
        """
        Apply step to each contract once step was applied to all its bases, in the order of
        contracts otherwise. Fail if the bases of some contracts are never done.
        """
        for contract in self._underlying_contract_to_parser.values():
            contract.set_is_analyzed(False)
        pending = contracts
        while pending:
            waiting = []
            for contract in pending:
                if all(
                    self._underlying_contract_to_parser[base].is_analyzed
                    for base in contract.underlying_contract.inheritance
                ):
                    step(contract)
                    contract.set_is_analyzed(True)
                else:
                    waiting.append(contract)
            if len(waiting) == len(pending):
                raise SlitherException(
                    "The bases of these contracts can never be analyzed before them (cyclic "
                    f"inheritance?): {', '.join(_describe_contracts(waiting))}"
                )
            pending = waiting

    def _parse_struct_var_modifiers_functions(self, contract: ContractSolc) -> None:
        contract.parse_structs()  # struct can refer another struct
        contract.parse_state_variables()
        contract.parse_modifiers()
        contract.parse_functions()
        contract.parse_custom_errors()
        contract.parse_type_alias()

    def _analyze_struct_events(self, contract: ContractSolc) -> None:
        contract.analyze_constant_state_variables()

        # Struct can refer to enum, or state variables
        contract.analyze_structs()
        # Event can refer to struct
        contract.analyze_events()

        contract.analyze_custom_errors()

        # Must be here since it can use top level variables hence they must be analyzed
        contract.analyze_storage_layout()

    def _analyze_top_level_structures(self) -> None:
        try:
            for struct in self._structures_top_level_parser:
                struct.analyze()
        except (VariableNotFound, KeyError) as e:
            raise SlitherException(f"Missing struct {e} during top level structure analyze") from e

    def _analyze_top_level_variables(self) -> None:
        try:
            for var in self._variables_top_level_parser:
                var.analyze(var)
        except (VariableNotFound, KeyError) as e:
            raise SlitherException(f"Missing {e} during variable analyze") from e

    def _analyze_top_level_events(self) -> None:
        try:
            for event in self._events_top_level_parser:
                event.analyze()
        except (VariableNotFound, KeyError) as e:
            raise SlitherException(f"Missing event {e} during top level event analyze") from e

    def _analyze_params_top_level_function(self) -> None:
        for func_parser in self._functions_top_level_parser:
            func_parser.analyze_params()
            self._compilation_unit.add_function(func_parser.underlying_function)

    def _analyze_top_level_using_for(self) -> None:
        for using_for in self._using_for_top_level_parser:
            using_for.analyze()

    def _analyze_params_custom_error(self) -> None:
        for custom_error_parser in self._custom_error_parser:
            custom_error_parser.analyze_params()

    def _analyze_content_top_level_function(self) -> None:
        try:
            for func_parser in self._functions_top_level_parser:
                func_parser.analyze_content()
        except (VariableNotFound, KeyError) as e:
            raise SlitherException(f"Missing {e} during top level function analyze") from e

    def _analyze_variables_modifiers_functions(self, contract: ContractSolc) -> None:
        # State variables, modifiers and functions can refer to anything

        contract.analyze_params_modifiers()
        contract.analyze_params_functions()
        self._analyze_params_top_level_function()
        self._analyze_params_custom_error()

        contract.analyze_state_variables()

        contract.analyze_content_modifiers()
        contract.analyze_content_functions()
        self._analyze_content_top_level_function()

    def lower_to_slithir(self) -> None:
        """The SlithIR of every function and modifier"""
        for contract in self._compilation_unit.contracts:
            contract.add_constructor_variables()

            # Once per declaration: the bindings of inherited functions share the body
            for func in contract.functions_and_modifiers_with_body:
                try:
                    func.generate_slithir_and_analyze()

                except AttributeError as e:
                    # This can happens for example if there is a call to an interface
                    # And the interface is redefined due to contract's name reuse
                    # But the available version misses some functions
                    self._underlying_contract_to_parser[contract].log_incorrect_parsing(
                        f"Impossible to generate IR for {contract.name}.{func.name} ({func.source_mapping}):\n {e}"
                    )
                except Exception as e:
                    func_expressions = "\n".join([f"\t{ex}" for ex in func.expressions])
                    logger.error(
                        f"\nFailed to generate IR for {contract.name}.{func.name}. Please open an issue https://github.com/crytic/slither/issues.\n{contract.name}.{func.name} ({func.source_mapping}):\n "
                        f"{func_expressions}"
                    )
                    raise e

        for func in self._compilation_unit.functions_top_level:
            try:
                func.generate_slithir_and_analyze()
            except AttributeError as e:
                logger.error(
                    f"Impossible to generate IR for top level function {func.name} ({func.source_mapping}):\n {e}"
                )
            except Exception as e:
                func_expressions = "\n".join([f"\t{ex}" for ex in func.expressions])
                logger.error(
                    f"\nFailed to generate IR for top level function {func.name}. Please open an issue https://github.com/crytic/slither/issues.\n{func.name} ({func.source_mapping}):\n "
                    f"{func_expressions}"
                )
                raise e

    def build_ssa(self) -> None:
        """The SSA of every function; it looks at the storage the callees return, so all the
        IR comes first"""
        from slither.slithir.utils.ssa import add_ssa_ir_to_contracts

        try:
            add_ssa_ir_to_contracts(self._compilation_unit.contracts)
        except Exception as e:
            logger.error(
                "\nFailed to convert IR to SSA. Please open an issue https://github.com/crytic/slither/issues.\n "
            )
            raise e

        for func in self._compilation_unit.functions_top_level:
            try:
                func.generate_slithir_ssa({})
            except Exception as e:
                func_expressions = "\n".join([f"\t{ex}" for ex in func.expressions])
                logger.error(
                    f"\nFailed to convert IR to SSA for top level function {func.name}. Please open an issue https://github.com/crytic/slither/issues.\n{func.name} ({func.source_mapping}):\n "
                    f"{func_expressions}"
                )
                raise e

    # endregion


def __getattr__(name: str) -> type[SolidityCompilationUnit]:
    if name == "SlitherCompilationUnitSolc":
        warnings.warn(
            "SlitherCompilationUnitSolc is deprecated and will be removed in a future release; "
            "use SolidityCompilationUnit from the same module",
            DeprecationWarning,
            stacklevel=2,
        )
        return SolidityCompilationUnit
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
