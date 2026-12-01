import math
from enum import Enum
from typing import TYPE_CHECKING

from crytic_compile import CompilationUnit, CryticCompile
from crytic_compile.compiler.compiler import CompilerVersion
from crytic_compile.utils.naming import Filename

from slither.analyses.manager import Analysis, AnalysisContext, AnalysisManager
from slither.core.context.context import Context
from slither.exceptions import SlitherException
from slither.core.declarations import (
    Contract,
    Pragma,
    Import,
    Function,
    Modifier,
)
from slither.core.declarations.custom_error_top_level import CustomErrorTopLevel
from slither.core.declarations.enum_top_level import EnumTopLevel
from slither.core.declarations.event_top_level import EventTopLevel
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.declarations.structure_top_level import StructureTopLevel
from slither.core.declarations.using_for_top_level import UsingForTopLevel
from slither.core.scope.scope import FileScope
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.type_alias import TypeAliasTopLevel
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.slithir.operations import InternalCall
from slither.slithir.variables import Constant

if TYPE_CHECKING:
    from slither.core.slither_core import SlitherCore


def parse_version(version: str) -> tuple[int, int, int]:
    """A compiler version such as "0.8.19+commit.7dd6d404" as (0, 8, 19)"""
    major, minor, patch = (int(part) for part in version.split("+")[0].split(".")[:3])
    return major, minor, patch


class Language(Enum):
    SOLIDITY = "solidity"
    VYPER = "vyper"

    @staticmethod
    def from_str(label: str) -> "Language":
        if label == "solc":
            return Language.SOLIDITY
        if label == "vyper":
            return Language.VYPER

        raise ValueError(f"Unknown language: {label}")


class SlitherCompilationUnit(Context):
    def __init__(
        self,
        core: "SlitherCore",
        crytic_compilation_unit: CompilationUnit | None,
        compiler_version: CompilerVersion | None = None,
    ) -> None:
        """
        A compilation unit is built either from crytic-compile's output, or, without any
        compilation artifact, from a compiler version alone (e.g. when loading SlithIR text).
        """
        super().__init__()
        # The analyses of the unit, computed on demand (slither.analyses.manager)
        self.analyses = AnalysisManager(self)
        self._context = AnalysisContext(self)

        self._core = core
        self._crytic_compile_compilation_unit = crytic_compilation_unit
        if crytic_compilation_unit is not None:
            compiler_version = crytic_compilation_unit.compiler_version
        if compiler_version is None:
            raise ValueError("A compilation unit needs a crytic-compile unit or a compiler version")
        self._compiler_version: CompilerVersion = compiler_version
        self._language = Language.from_str(compiler_version.compiler)

        # Top level object
        self.contracts: list[Contract] = []
        self._structures_top_level: list[StructureTopLevel] = []
        self._enums_top_level: list[EnumTopLevel] = []
        self._events_top_level: list[EventTopLevel] = []
        # The number of names bound to each declaration, by id() (filled by the resolver)
        self._declaration_uses: dict[int, int] = {}
        self._variables_top_level: list[TopLevelVariable] = []
        self._functions_top_level: list[FunctionTopLevel] = []
        self._using_for_top_level: list[UsingForTopLevel] = []
        self._pragma_directives: list[Pragma] = []
        self._import_directives: list[Import] = []
        self._custom_errors: list[CustomErrorTopLevel] = []
        self._type_aliases: dict[str, TypeAliasTopLevel] = {}

        # Insertion ordered: a set would order them by address, which changes between runs
        self._all_functions: dict[Function, None] = {}
        self._all_modifiers: dict[Modifier, None] = {}

        # Memoize
        self._all_state_variables: dict[StateVariable, None] | None = None

        self._persistent_storage_layouts: dict[str, dict[str, tuple[int, int]]] = {}
        self._transient_storage_layouts: dict[str, dict[str, tuple[int, int]]] = {}

        self._contract_with_missing_inheritance: set[Contract] = set()

        # Reverse inheritance map: parent -> list of all derived contracts
        self._derived_contracts_map: dict[Contract, list[Contract]] | None = None

        self._source_units: dict[int, str] = {}

        self.counter_slithir_tuple = 0
        self.counter_slithir_temporary = 0
        self.counter_slithir_reference = 0

        self.scopes: dict[Filename, FileScope] = {}

        # Cache for filename lookups: file_index -> (Filename, is_dependency)
        # Used by _convert_source_mapping to avoid repeated expensive lookups
        self._filename_lookup_cache: dict[int, tuple[Filename, bool]] = {}

    @property
    def core(self) -> "SlitherCore":
        return self._core

    @property
    def source_units(self) -> dict[int, str]:
        return self._source_units

    # endregion
    ###################################################################################
    ###################################################################################
    # region Compiler
    ###################################################################################
    ###################################################################################
    @property
    def language(self) -> Language:
        return self._language

    @property
    def is_vyper(self) -> bool:
        return self._language == Language.VYPER

    @property
    def is_solidity(self) -> bool:
        return self._language == Language.SOLIDITY

    @property
    def compiler_version(self) -> CompilerVersion:
        return self._compiler_version

    @property
    def via_ir(self) -> bool | None:
        """Whether solc generated the code through Yul (`--via-ir`, `settings.viaIR`).

        None when the compilation artifacts do not say (e.g. crytic-compile's standard export),
        and for Vyper, which has a single pipeline. The two solc pipelines differ in evaluation
        order, constructor order and modifiers; see `legacy_codegen`.
        """
        if self.is_vyper:
            return None
        return self._compiler_version.via_ir

    @property
    def legacy_codegen(self) -> bool:
        """Whether SlithIR follows solc's legacy code generator rather than via-IR.

        An unknown pipeline is solc's default, the legacy code generator. Always False for Vyper.
        """
        return self.is_solidity and self.via_ir is not True

    @property
    def solc_version(self) -> str:
        # TODO: make version a non optional argument of compiler version in cc
        version = self._compiler_version.version
        if version is None:
            raise SlitherException("The compiler version is unknown")
        return version

    @property
    def solc_version_tuple(self) -> tuple[int, int, int]:
        """solc_version as (major, minor, patch)"""
        return parse_version(self.solc_version)

    def solc_at_least(self, major: int, minor: int, patch: int = 0) -> bool:
        """Whether the compiler version is major.minor.patch or later"""
        return self.solc_version_tuple >= (major, minor, patch)

    @property
    def has_crytic_compile(self) -> bool:
        """False when the unit was built without compilation artifacts (e.g. from SlithIR text)."""
        return self._crytic_compile_compilation_unit is not None

    @property
    def crytic_compile_compilation_unit(self) -> CompilationUnit:
        if self._crytic_compile_compilation_unit is None:
            raise SlitherException(
                "This compilation unit has no compilation artifacts (it was built from SlithIR)"
            )
        return self._crytic_compile_compilation_unit

    @property
    def crytic_compile(self) -> CryticCompile:
        return self.crytic_compile_compilation_unit.crytic_compile

    # endregion
    ###################################################################################
    ###################################################################################
    # region Pragma attributes
    ###################################################################################
    ###################################################################################

    @property
    def pragma_directives(self) -> list[Pragma]:
        """list(core.declarations.Pragma): Pragma directives."""
        return self._pragma_directives

    @property
    def import_directives(self) -> list[Import]:
        """list(core.declarations.Import): Import directives"""
        return self._import_directives

    # endregion
    ###################################################################################
    ###################################################################################
    # region Contracts
    ###################################################################################
    ###################################################################################

    @property
    def contracts_derived(self) -> list[Contract]:
        """list(Contract): List of contracts that are derived and not inherited."""
        inherited = {id(base) for contract in self.contracts for base in contract.inheritance}
        return [c for c in self.contracts if id(c) not in inherited]

    def get_contract_from_name(self, contract_name: str | Constant) -> list[Contract]:
        """
            Return a list of contract from a name
        Args:
            contract_name (str): name of the contract
        Returns:
            List[Contract]
        """
        return [c for c in self.contracts if c.name == contract_name]

    # endregion
    ###################################################################################
    ###################################################################################
    # region Functions and modifiers
    ###################################################################################
    ###################################################################################

    @property
    def functions(self) -> list[Function]:
        return list(self._all_functions)

    def add_function(self, func: Function) -> None:
        self._all_functions[func] = None

    @property
    def modifiers(self) -> list[Modifier]:
        return list(self._all_modifiers)

    def add_modifier(self, modif: Modifier) -> None:
        self._all_modifiers[modif] = None

    @property
    def functions_and_modifiers(self) -> list[Function]:
        return self.functions + list(self.modifiers)

    def propagate_function_calls(self) -> None:
        """The internal call sites of each function, whose arguments Function.link_ssa binds
        to the function's entry parameters"""
        from slither.core.declarations.binding import CallKind, call_of

        for f in self.functions_and_modifiers:
            for node in f.nodes:
                for ir in node.irs_ssa_of(InternalCall):
                    call = call_of(f, ir)
                    assert call is not None and call.kind is CallKind.INTERNAL
                    callee = call.inline_callee
                    assert callee is not None, f"Unresolved internal call {ir}"
                    callee.add_reachable_from_node(node, ir)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Variables
    ###################################################################################
    ###################################################################################

    @property
    def state_variables(self) -> list[StateVariable]:
        if self._all_state_variables is None:
            state_variabless = [c.state_variables for c in self.contracts]
            state_variables = [item for sublist in state_variabless for item in sublist]
            self._all_state_variables = dict.fromkeys(state_variables)
        return list(self._all_state_variables)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Top level
    ###################################################################################
    ###################################################################################

    @property
    def structures_top_level(self) -> list[StructureTopLevel]:
        return self._structures_top_level

    @property
    def enums_top_level(self) -> list[EnumTopLevel]:
        return self._enums_top_level

    @property
    def declaration_uses(self) -> dict[int, int]:
        """The number of names bound to each declaration, by id() of its object"""
        return self._declaration_uses

    def uses(self, declaration: object) -> int:
        """How many names of the source denote declaration (a function, modifier, event,
        error, ...), as the resolver bound them: calls, emits, reverts, modifier invocations,
        selectors and function values. 0 for a frontend without the resolver (Vyper)."""
        return self._declaration_uses.get(id(declaration), 0)

    @property
    def events_top_level(self) -> list[EventTopLevel]:
        return self._events_top_level

    @property
    def variables_top_level(self) -> list[TopLevelVariable]:
        return self._variables_top_level

    @property
    def functions_top_level(self) -> list[FunctionTopLevel]:
        return self._functions_top_level

    @property
    def using_for_top_level(self) -> list[UsingForTopLevel]:
        return self._using_for_top_level

    @property
    def custom_errors(self) -> list[CustomErrorTopLevel]:
        return self._custom_errors

    @property
    def type_aliases(self) -> dict[str, TypeAliasTopLevel]:
        return self._type_aliases

    # endregion
    ###################################################################################
    ###################################################################################
    # region Internals
    ###################################################################################
    ###################################################################################

    @property
    def contracts_with_missing_inheritance(self) -> set[Contract]:
        return self._contract_with_missing_inheritance

    def _build_derived_contracts_map(self) -> dict[Contract, list[Contract]]:
        """Build reverse inheritance mapping for O(1) derived_contracts lookup."""
        from collections import defaultdict

        derived_map: dict[Contract, list[Contract]] = defaultdict(list)
        for contract in self.contracts:
            for parent in contract.inheritance:
                if contract not in derived_map[parent]:
                    derived_map[parent].append(contract)
        return dict(derived_map)

    @property
    def derived_contracts_map(self) -> dict[Contract, list[Contract]]:
        """Cached reverse inheritance map: parent contract -> list of all derived contracts."""
        if self._derived_contracts_map is None:
            self._derived_contracts_map = self._build_derived_contracts_map()
        return self._derived_contracts_map

    # endregion
    ###################################################################################
    ###################################################################################
    # region Scope
    ###################################################################################
    ###################################################################################

    def get_scope(self, filename_str: str) -> FileScope:
        filename = self.crytic_compile.filename_lookup(filename_str)

        if filename not in self.scopes:
            self.scopes[filename] = FileScope(filename)

        return self.scopes[filename]

    # endregion
    ###################################################################################
    ###################################################################################
    # region Storage Layouts
    ###################################################################################
    ###################################################################################

    def compute_storage_layout(self) -> None:
        """The slots solc assigns to the state variables (Vyper's come from the compiler's
        layout, see set_storage_slot). Request STORAGE_LAYOUT rather than calling this."""
        assert self.is_solidity

        # Every contract, not only the most derived ones: a base can be deployed too
        for contract in self.contracts:
            self._compute_storage_layout(
                contract.name,
                contract.storage_variables_ordered,
                False,
                contract.custom_storage_layout,
            )
            self._compute_storage_layout(
                contract.name, contract.transient_variables_ordered, True, None
            )

    def _compute_storage_layout(
        self,
        contract_name: str,
        state_variables_ordered: list[StateVariable],
        is_transient: bool,
        custom_storage_layout: int | None,
    ):
        if is_transient:
            slot = 0
            self._transient_storage_layouts[contract_name] = {}
        else:
            slot = custom_storage_layout if custom_storage_layout is not None else 0
            self._persistent_storage_layouts[contract_name] = {}

        offset = 0
        for var in state_variables_ordered:
            var_type = var.type
            assert var_type is not None, f"{var} is untyped"
            size, new_slot = var_type.storage_size

            if new_slot:
                if offset > 0:
                    slot += 1
                    offset = 0
            elif size + offset > 32:
                slot += 1
                offset = 0

            if is_transient:
                self._transient_storage_layouts[contract_name][var.canonical_name] = (
                    slot,
                    offset,
                )
            else:
                self._persistent_storage_layouts[contract_name][var.canonical_name] = (
                    slot,
                    offset,
                )

            if new_slot:
                slot += math.ceil(size / 32)
            else:
                offset += size

    def set_storage_slot(
        self, contract: Contract, var: StateVariable, slot: int, offset: int
    ) -> None:
        """Record the slot of var in contract, for compilers that report the layout (Vyper)."""
        layouts = (
            self._persistent_storage_layouts if var.is_stored else self._transient_storage_layouts
        )
        layouts.setdefault(contract.name, {})[var.canonical_name] = (slot, offset)

    def storage_layout_of(self, contract: Contract, var: StateVariable) -> tuple[int, int]:
        self.analyses.get(STORAGE_LAYOUT)
        if var.is_stored:
            return self._persistent_storage_layouts[contract.name][var.canonical_name]
        return self._transient_storage_layouts[contract.name][var.canonical_name]

    # endregion


def _storage_layout(compilation_unit: SlitherCompilationUnit) -> None:
    if compilation_unit.is_solidity:
        compilation_unit.compute_storage_layout()


# The storage slot and offset of every state variable, per contract (storage_layout_of)
STORAGE_LAYOUT: Analysis[None] = Analysis("storage-layout", _storage_layout)
