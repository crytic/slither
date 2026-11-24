"""
Vyper frontend entry point: turns the annotated ASTs of a compilation into Slither objects.

Each Vyper module (``.vy``) and interface (``.vyi`` or inline ``interface``) becomes a
``Contract``. A module that imports other modules (``initializes:``, ``uses:`` or plain
calls to stateless modules) includes their code: it inherits their state variables and gets
its own copy of their internal functions, of their ``__init__``, and of the external
functions it ``exports:``, the same way a Solidity contract inherits from its bases.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from slither.analyses.data_dependency.data_dependency import compute_dependency
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.contract import Contract
from slither.core.declarations.enum import Enum
from slither.core.declarations.event import Event
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.structure import Structure
from slither.core.expressions.expression import Expression
from slither.core.variables.state_variable import StateVariable
from slither.exceptions import SlitherException
from slither.vyper_parsing.ast.ast import parse_module
from slither.vyper_parsing.ast.types import DeclRef
from slither.vyper_parsing.compilation import (
    MIN_VYPER_VERSION,
    parse_vyper_version,
    unsupported_version_message,
)
from slither.vyper_parsing.declarations.contract import ContractVyper
from slither.vyper_parsing.declarations.function import FunctionVyper

Declaration = Contract | FunctionContract | StateVariable | Event

_NO_SOURCE = "-1:-1:-1"
_BUILTIN_SOURCE_ID_BASE = 1_000_000


def _renumber_source_mapping(raw: Any, source_id: int) -> None:
    if isinstance(raw, dict):
        src = raw.get("src")
        if isinstance(src, str) and src.count(":") == 2:
            start, length, _ = src.split(":")
            raw["src"] = f"{start}:{length}:{source_id}"
        for value in raw.values():
            _renumber_source_mapping(value, source_id)
    elif isinstance(raw, list):
        for value in raw:
            _renumber_source_mapping(value, source_id)


def _strip_source_mapping(raw: Any) -> None:
    """Drop the offsets of a module whose source is unavailable (bundled in the compiler)."""
    if isinstance(raw, dict):
        if "src" in raw:
            raw["src"] = _NO_SOURCE
        for value in raw.values():
            _strip_source_mapping(value)
    elif isinstance(raw, list):
        for value in raw:
            _strip_source_mapping(value)


@dataclass
class VyperCompilationUnit:
    _compilation_unit: SlitherCompilationUnit
    _parsed: bool = False
    _analyzed: bool = False
    _underlying_contract_to_parser: dict[Contract, ContractVyper] = field(default_factory=dict)
    _contracts_by_id: dict[int, Contract] = field(default_factory=dict)
    _modules_by_source_id: dict[int, ContractVyper] = field(default_factory=dict)
    _declarations: dict[DeclRef, Declaration] = field(default_factory=dict)
    _functions: dict[tuple[int, DeclRef], FunctionContract] = field(default_factory=dict)
    _function_parsers: dict[FunctionContract, FunctionVyper] = field(default_factory=dict)
    _interface_functions: dict[tuple[DeclRef, int], FunctionContract] = field(default_factory=dict)
    _modules_by_path: dict[str, ContractVyper] = field(default_factory=dict)
    _layouts: dict[Contract, dict[str, Any]] = field(default_factory=dict)
    _next_contract_id: int = 0

    def __post_init__(self) -> None:
        version = parse_vyper_version(self._compilation_unit.compiler_version.version or "")
        if not version.is_supported:
            raise SlitherException(unsupported_version_message(version, "vyper"))

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._compilation_unit

    @property
    def underlying_contract_to_parser(self) -> dict[Contract, ContractVyper]:
        return self._underlying_contract_to_parser

    @property
    def modules(self) -> list[ContractVyper]:
        return list(self._modules_by_source_id.values())

    def new_contract(self, contract: Contract, parser: ContractVyper) -> None:
        contract.id = self._next_contract_id
        self._next_contract_id += 1
        self._underlying_contract_to_parser[contract] = parser

    def register_declaration(self, ref: DeclRef, declaration: Declaration) -> None:
        self._declarations[ref] = declaration

    def declaration(self, ref: DeclRef) -> Declaration | None:
        # References to the interfaces bundled with the compiler are ambiguous (they share
        # a negative source id): they are resolved by name instead
        if ref.source_id < 0:
            return None
        return self._declarations.get(ref)

    def contract_from_decl(self, ref: DeclRef) -> Contract | None:
        declaration = self.declaration(ref)
        return declaration if isinstance(declaration, Contract) else None

    def register_function(
        self, contract: Contract, ref: DeclRef, function: FunctionContract
    ) -> None:
        """Record the function analyzed in contract for the definition ref."""
        self._functions[(contract.id, ref)] = function
        if function.contract_declarer is contract:
            self.register_declaration(ref, function)

    def function_in(self, contract: Contract, ref: DeclRef) -> FunctionContract | None:
        """The copy, in contract, of the function defined at ref (internal calls)."""
        return self._functions.get((contract.id, ref))

    def register_interface_function(
        self, ref: DeclRef, arity: int, function: FunctionContract
    ) -> None:
        self._interface_functions[(ref, arity)] = function

    def declared_function(self, ref: DeclRef, arity: int | None = None) -> FunctionContract | None:
        """
        The function defined at ref, in the contract that declares it (external calls). For
        interface functions, arity selects the ABI function taking that many arguments.
        """
        if arity is not None and (ref, arity) in self._interface_functions:
            return self._interface_functions[(ref, arity)]
        declaration = self.declaration(ref)
        return declaration if isinstance(declaration, FunctionContract) else None

    def register_function_parser(self, function: FunctionContract, parser: FunctionVyper) -> None:
        self._function_parsers[function] = parser

    def default_arguments(self, function: FunctionContract) -> list[Expression]:
        parser = self._function_parsers.get(function)
        return parser.default_arguments() if parser is not None else []

    def module_from_source_id(self, source_id: int) -> ContractVyper | None:
        return self._modules_by_source_id.get(source_id)

    def find_type_anywhere(self, name: str) -> Structure | Enum | Contract | None:
        for parser in self._underlying_contract_to_parser.values():
            declaration = parser.find_own_type(name)
            if declaration is not None:
                return declaration
        return None

    def parse_module(
        self, raw: dict[str, Any], filename: str, layout: dict[str, Any] | None = None
    ) -> None:
        source_id = int(raw.get("source_id", 0))
        core = self._compilation_unit.core
        if source_id < 0:
            # The interfaces bundled with the compiler share one negative source id
            source_id = _BUILTIN_SOURCE_ID_BASE + len(self._modules_by_path)
            _renumber_source_mapping(raw, source_id)
        if os.path.isfile(filename):
            if filename not in core.source_code:
                core.add_source_code(filename)
        else:
            _strip_source_mapping(raw)
        self._compilation_unit.source_units[source_id] = filename
        raw["source_id"] = source_id
        module = parse_module(raw)

        scope = self._compilation_unit.get_scope(filename)
        contract = Contract(self._compilation_unit, scope)
        contract.set_offset(module.src, self._compilation_unit)
        parser = ContractVyper(self, contract, module)
        if layout is not None:
            self._layouts[contract] = layout
        self._modules_by_source_id[source_id] = parser
        for path in (module.path, module.resolved_path, filename):
            self._modules_by_path[path] = parser
        self.register_declaration(DeclRef(source_id=source_id, node_id=module.node_id), contract)

    def module_from_path(self, path: str) -> ContractVyper | None:
        return self._modules_by_path.get(path)

    def parse_contracts(self) -> None:
        parsers = list(self._underlying_contract_to_parser.values())
        for parser in parsers:
            parser.resolve_imports()
        for parser in parsers:
            parser.parse_declarations()
        for parser in parsers:
            parser.resolve_includes()
        for contract, parser in self._underlying_contract_to_parser.items():
            self._contracts_by_id[contract.id] = contract
            self._compilation_unit.contracts.append(contract)
            contract.file_scope.contracts[contract.name] = contract
            parser.declare_functions()
        self._parsed = True

    def analyze_contracts(self) -> None:
        if not self._parsed:
            raise SlitherException("Parse the contract before running analyses")
        parsers = list(self._underlying_contract_to_parser.values())
        # Constants can be used in types (array lengths) and in other constants
        for parser in parsers:
            parser.analyze_constants()
        for parser in parsers:
            parser.analyze_types()
        for parser in parsers:
            parser.analyze_state_variables()
        for parser in parsers:
            parser.analyze_function_signatures()
        for parser in parsers:
            parser.analyze_function_bodies()

        self._convert_to_slithir()
        compute_dependency(self._compilation_unit)
        for contract, layout in self._layouts.items():
            self._set_storage_layout(
                contract, self._underlying_contract_to_parser[contract], layout
            )
        self._analyzed = True

    def _set_storage_layout(
        self, contract: Contract, module: ContractVyper, layout: dict[str, Any]
    ) -> None:
        """Record the slots of the compiler's layout (``vyper -f layout``)."""
        for section in ("storage_layout", "transient_storage_layout"):
            self._set_slots(contract, module, layout.get(section, {}))

    def _set_slots(self, contract: Contract, module: ContractVyper, slots: dict[str, Any]) -> None:
        for name, entry in slots.items():
            if not isinstance(entry, dict):
                continue
            if "slot" in entry:
                variable = module.own_state_variables().get(name)
                if variable is not None:
                    self._compilation_unit.set_storage_slot(contract, variable, entry["slot"], 0)
                continue
            # The storage of an initialized module, named by its import alias
            imported = module.imported.get(name)
            if imported is not None:
                self._set_slots(contract, imported, entry)

    def _convert_to_slithir(self) -> None:
        for contract in self._compilation_unit.contracts:
            contract.add_constructor_variables()
            for func in contract.functions:
                func.generate_slithir_and_analyze()
            contract.convert_expression_to_slithir_ssa()

        self._compilation_unit.propagate_function_calls()
        for contract in self._compilation_unit.contracts:
            contract.fix_phi()
            contract.update_read_write_using_ssa()


__all__ = ["MIN_VYPER_VERSION", "VyperCompilationUnit"]
