"""
Parsing of a Vyper module, ``.vyi`` interface or inline ``interface`` into a ``Contract``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from slither.core.declarations.contract import Contract
from slither.core.declarations.custom_error_contract import CustomErrorContract
from slither.core.declarations.enum import Enum
from slither.core.declarations.enum_contract import EnumContract
from slither.core.declarations.event_contract import EventContract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.structure import Structure
from slither.core.declarations.structure_contract import StructureContract
from slither.core.variables.state_variable import StateVariable
from slither.solc_parsing.exceptions import ParsingError
from slither.vyper_parsing.ast.types import (
    ASTNode,
    Attribute,
    DeclRef,
    ErrorDef,
    EventDef,
    FlagDef,
    FunctionDef,
    ImportDecl,
    InterfaceDef,
    Module,
    ModuleDirective,
    Name,
    Pass,
    StructDef,
    Subscript,
    Tuple,
    VariableDecl,
)
from slither.vyper_parsing.declarations.custom_error import ErrorVyper
from slither.vyper_parsing.declarations.event import EventVyper
from slither.vyper_parsing.declarations.function import FunctionVyper, is_internal_definition
from slither.vyper_parsing.declarations.struct import StructVyper
from slither.vyper_parsing.expressions.context import ExpressionContext
from slither.vyper_parsing.variables.state_variable import StateVariableVyper

if TYPE_CHECKING:
    from slither.vyper_parsing.vyper_compilation_unit import VyperCompilationUnit

# Exporting ``lib.__interface__`` exports every external function of lib
_ALL_EXTERNALS = "__interface__"


def _directive_targets(annotation: ASTNode) -> list[ASTNode]:
    if isinstance(annotation, Tuple):
        return list(annotation.elements)
    return [annotation]


def _directive_module_name(node: ASTNode) -> str | None:
    """Module alias of ``initializes: lib`` / ``initializes: lib[dep := dep]`` / ``uses: lib``."""
    if isinstance(node, Subscript):
        node = node.value
    return node.id if isinstance(node, Name) else None


class ContractVyper:  # pylint: disable=too-many-instance-attributes
    def __init__(
        self,
        unit: VyperCompilationUnit,
        contract: Contract,
        node: Module | InterfaceDef,
        parent: ContractVyper | None = None,
    ) -> None:
        self.unit = unit
        self._contract = contract
        self._parent = parent
        self._node = node
        self.source_id: int = node.source_id if isinstance(node, Module) else 0
        self.nonreentrancy_by_default = False
        if isinstance(node, Module):
            contract.name = Path(node.path).stem
            contract.is_interface = node.is_interface
            self.nonreentrancy_by_default = node.nonreentrancy_by_default
        else:
            assert parent is not None
            self.source_id = parent.source_id
            contract.name = node.name
            contract.is_interface = True
        unit.new_contract(contract, self)

        self._function_defs: list[FunctionDef] = []
        self._event_defs: list[EventDef] = []
        self._error_defs: list[ErrorDef] = []
        self._variable_decls: list[VariableDecl] = []
        self._flag_defs: list[FlagDef] = []
        self._struct_defs: list[StructDef] = []
        self._imports: list[ImportDecl] = []
        self._directives: list[ModuleDirective] = []
        self._interfaces: dict[str, ContractVyper] = {}

        self._imported: dict[str, ContractVyper] = {}
        self._state_variables: dict[str, StateVariable] = {}
        self._variables_parser: list[StateVariableVyper] = []
        self._events_parser: list[EventVyper] = []
        self._errors_parser: list[ErrorVyper] = []
        self._structures_parser: list[StructVyper] = []
        self._functions_parser: list[FunctionVyper] = []
        self._included: list[ContractVyper] | None = None
        self._storage_layout: list[StateVariable] | None = None

        self._collect_items(node.body)

    # region Properties

    @property
    def underlying_contract(self) -> Contract:
        return self._contract

    @property
    def is_module(self) -> bool:
        """True for a ``.vy`` module (it has code), False for interfaces."""
        return not self._contract.is_interface

    @property
    def function_defs(self) -> list[FunctionDef]:
        return self._function_defs

    @property
    def imported(self) -> dict[str, ContractVyper]:
        return self._imported

    def declaration_context(self) -> ExpressionContext:
        return ExpressionContext(module=self, contract=self._contract, function=None)

    # endregion
    # region Collection

    def _collect_items(self, body: list[ASTNode]) -> None:
        collections: dict[type[ASTNode], list[Any]] = {
            FunctionDef: self._function_defs,
            EventDef: self._event_defs,
            VariableDecl: self._variable_decls,
            FlagDef: self._flag_defs,
            StructDef: self._struct_defs,
            ImportDecl: self._imports,
            ModuleDirective: self._directives,
            ErrorDef: self._error_defs,
        }
        for node in body:
            if type(node) in collections:
                collections[type(node)].append(node)
            elif isinstance(node, InterfaceDef):
                self._add_inline_interface(node)
            elif not isinstance(node, Pass):
                raise ParsingError(f"Unsupported top level Vyper statement {type(node).__name__}")

    def _add_inline_interface(self, node: InterfaceDef) -> None:
        compilation_unit = self._contract.compilation_unit
        contract = Contract(compilation_unit, self._contract.file_scope)
        contract.set_offset(node.src, compilation_unit)
        parser = ContractVyper(self.unit, contract, node, parent=self)
        self._interfaces[node.name] = parser
        self.unit.register_declaration(
            DeclRef(source_id=self.source_id, node_id=node.node_id), contract
        )

    # endregion
    # region Lookups

    def find_own_type(self, name: str) -> Structure | Enum | Contract | None:
        if name in self._contract.structures_as_dict:
            return self._contract.structures_as_dict[name]
        if name in self._contract.enums_as_dict:
            return self._contract.enums_as_dict[name]
        if name in self._interfaces:
            return self._interfaces[name].underlying_contract
        return None

    def find_type(self, name: str) -> Structure | Enum | Contract | None:
        found = self.find_own_type(name)
        if found is not None:
            return found
        imported = self._imported.get(name)
        if imported is not None:
            return imported.underlying_contract
        if self._parent is not None:
            return self._parent.find_type(name)
        return None

    def find_module(self, alias: str) -> ContractVyper | None:
        if alias in self._imported:
            return self._imported[alias]
        if self._parent is not None:
            return self._parent.find_module(alias)
        return None

    def find_state_variable(self, name: str) -> StateVariable | None:
        found = self._state_variables.get(name)
        if found is None and self._parent is not None:
            return self._parent.find_state_variable(name)
        return found

    def find_error(self, name: str) -> CustomErrorContract | None:
        return next(
            (p.underlying_error for p in self._errors_parser if p.underlying_error.name == name),
            None,
        )

    def find_event(self, name: str) -> EventContract | None:
        for event_parser in self._events_parser:
            if event_parser.underlying_event.name == name:
                return event_parser.underlying_event
        return None

    # endregion
    # region Declarations

    def resolve_imports(self) -> None:
        for imported in self._imports:
            module = None
            source_id = imported.import_source_id
            if source_id is not None and source_id >= 0:
                module = self.unit.module_from_source_id(source_id)
            elif imported.resolved_path is not None:
                module = self.unit.module_from_path(imported.resolved_path)
            if module is None:
                raise ParsingError(
                    f"Imported module {imported.qualified_name} was not compiled "
                    f"(imported by {self._contract.name})"
                )
            self._imported[imported.alias] = module

    def parse_declarations(self) -> None:
        self._parse_flags()
        self._parse_structs()
        self._parse_events()
        self._parse_errors()
        self._parse_state_variables()

    def _parse_flags(self) -> None:
        for flag in self._flag_defs:
            canonical_name = f"{self._contract.name}.{flag.name}"
            enum = EnumContract(flag.name, canonical_name, flag.members)
            enum.set_contract(self._contract)
            enum.set_offset(flag.src, self._contract.compilation_unit)
            self._contract.enums_as_dict[flag.name] = enum

    def _parse_structs(self) -> None:
        for struct in self._struct_defs:
            structure = StructureContract(self._contract.compilation_unit)
            structure.set_contract(self._contract)
            structure.set_offset(struct.src, self._contract.compilation_unit)
            self._structures_parser.append(StructVyper(structure, struct, self))
            self._contract.structures_as_dict[structure.name] = structure

    def _parse_events(self) -> None:
        for event_def in self._event_defs:
            event = EventContract()
            event.set_contract(self._contract)
            event.set_offset(event_def.src, self._contract.compilation_unit)
            self._events_parser.append(EventVyper(event, event_def, self))
            self.unit.register_declaration(
                DeclRef(source_id=self.source_id, node_id=event_def.node_id), event
            )

    def _parse_errors(self) -> None:
        for error_def in self._error_defs:
            error = CustomErrorContract(self._contract.compilation_unit)
            error.set_contract(self._contract)
            error.set_offset(error_def.src, self._contract.compilation_unit)
            self._errors_parser.append(ErrorVyper(error, error_def, self))

    def _parse_state_variables(self) -> None:
        for declaration in self._variable_decls:
            variable = StateVariable()
            variable.set_contract(self._contract)
            variable.set_offset(declaration.src, self._contract.compilation_unit)
            self._variables_parser.append(StateVariableVyper(variable, declaration, self))
            self._state_variables[declaration.target.id] = variable
            self._contract.variables_as_dict[declaration.target.id] = variable
            self.unit.register_declaration(
                DeclRef(source_id=self.source_id, node_id=declaration.node_id), variable
            )

    # endregion
    # region Modules

    def included_modules(self) -> list[ContractVyper]:
        """Modules whose code is part of this module, directly or through other modules."""
        if self._included is None:
            self._included = []
            if self.is_module:
                for module in self._imported.values():
                    if not module.is_module or module is self:
                        continue
                    for included in [module, *module.included_modules()]:
                        if included is not self and included not in self._included:
                            self._included.append(included)
        return self._included

    def storage_layout(self) -> list[StateVariable]:
        """State variables in allocation order: ``initializes: lib`` allocates lib's storage."""
        if self._storage_layout is None:
            layout: list[StateVariable] = []
            initialized = {
                _directive_module_name(target)
                for directive in self._directives
                if directive.kind == "initializes"
                for target in _directive_targets(directive.annotation)
            }
            for node in self._node.body:
                if isinstance(node, VariableDecl):
                    layout.append(self._state_variables[node.target.id])
                elif isinstance(node, ModuleDirective) and node.kind == "initializes":
                    for target in _directive_targets(node.annotation):
                        name = _directive_module_name(target)
                        if name is not None and name in initialized and name in self._imported:
                            layout.extend(self._imported[name].storage_layout())
            self._storage_layout = layout
        return self._storage_layout

    def _exported_functions(self) -> set[DeclRef]:
        exported: set[DeclRef] = set()
        for directive in self._directives:
            if directive.kind != "exports":
                continue
            for target in _directive_targets(directive.annotation):
                exported |= self._exported_by(target)
        return exported

    def _exported_by(self, target: ASTNode) -> set[DeclRef]:
        if not isinstance(target, Attribute) or not isinstance(target.value, Name):
            raise ParsingError(f"Unsupported exports target at {target.src}")
        module = self.find_module(target.value.id)
        if module is None:
            raise ParsingError(f"Unknown module {target.value.id} at {target.src}")
        return {
            DeclRef(source_id=module.source_id, node_id=f.node_id)
            for f in module.function_defs
            if not is_internal_definition(f)
            and (target.attr == _ALL_EXTERNALS or f.name == target.attr)
        }

    def resolve_includes(self) -> None:
        if not self.is_module:
            return
        included = self.included_modules()
        direct = [m.underlying_contract for m in self._imported.values() if m in included]
        self._contract.set_inheritance([m.underlying_contract for m in included], direct, [])
        layout = self.storage_layout()
        self._contract.add_state_variables_ordered(layout)
        for module in included:
            for name, variable in module.own_state_variables().items():
                key = (
                    name
                    if name not in self._contract.variables_as_dict
                    else variable.canonical_name
                )
                self._contract.variables_as_dict.setdefault(key, variable)
        for variable in self._state_variables.values():
            if variable not in layout:
                self._contract.add_state_variables_ordered([variable])

    def own_state_variables(self) -> dict[str, StateVariable]:
        return self._state_variables

    def _new_function(
        self, definition: FunctionDef, module: ContractVyper, arity: int | None = None
    ) -> FunctionContract:
        compilation_unit = self._contract.compilation_unit
        function = FunctionContract(compilation_unit)
        function.set_offset(definition.src, compilation_unit)
        function.set_contract(self._contract)
        function.set_contract_declarer(module.underlying_contract)
        parser = FunctionVyper(function, definition, module, self, arity)
        self._functions_parser.append(parser)
        return function

    def _declare_interface_function(self, definition: FunctionDef) -> None:
        """One interface function per ABI signature: defaults add shorter signatures."""
        ref = DeclRef(source_id=self.source_id, node_id=definition.node_id)
        n_args = len(definition.args.args)
        function = None
        for arity in range(n_args - len(definition.args.defaults), n_args + 1):
            function = self._new_function(definition, self, arity)
            self.unit.register_interface_function(ref, arity, function)
        assert function is not None
        self.unit.register_function(self._contract, ref, function)

    def declare_functions(self) -> None:
        if not self.is_module:
            for definition in self._function_defs:
                self._declare_interface_function(definition)
            return
        for definition in self._function_defs:
            ref = DeclRef(source_id=self.source_id, node_id=definition.node_id)
            self.unit.register_function(self._contract, ref, self._new_function(definition, self))
        exported = self._exported_functions()
        for module in self.included_modules():
            for definition in module.function_defs:
                ref = DeclRef(source_id=module.source_id, node_id=definition.node_id)
                # Imported `__init__` functions are called from the importer's `__init__`
                is_deploy = definition.name == "__init__"
                if is_internal_definition(definition) or is_deploy or ref in exported:
                    function = self._new_function(definition, module)
                    self.unit.register_function(self._contract, ref, function)

    # endregion
    # region Analyses

    def analyze_constants(self) -> None:
        for variable_parser in self._variables_parser:
            variable_parser.analyze_constant_value()

    def analyze_types(self) -> None:
        for structure_parser in self._structures_parser:
            structure_parser.analyze()
        for variable_parser in self._variables_parser:
            variable_parser.analyze_type()
        for event_parser in self._events_parser:
            event_parser.analyze()
            event = event_parser.underlying_event
            self._contract.events_as_dict[event.full_name] = event
        for error_parser in self._errors_parser:
            error_parser.analyze()
            error = error_parser.underlying_error
            self._contract.custom_errors_as_dict[error.name] = error

    def analyze_state_variables(self) -> None:
        for variable_parser in self._variables_parser:
            variable_parser.analyze_value()

    def analyze_function_signatures(self) -> None:
        for function_parser in self._functions_parser:
            function_parser.analyze_params()
            function = function_parser.underlying_function
            self._contract.add_function(function)
            self._contract.compilation_unit.add_function(function)

    def analyze_function_bodies(self) -> None:
        for function_parser in self._functions_parser:
            function_parser.analyze_content()

    # endregion

    def __hash__(self) -> int:
        return self._contract.id
