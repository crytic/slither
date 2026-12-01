"""
Main module
"""

import json
import logging
import os
import pathlib
from collections import defaultdict
from collections.abc import Iterator
from typing import Any, TypeVar

from crytic_compile import CryticCompile
from crytic_compile.utils.naming import Filename

from slither.core.declarations.contract_level import ContractLevel
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.context.context import Context
from slither.core.declarations import Contract, FunctionContract
from slither.core.declarations.top_level import TopLevel
from slither.core.filtering import ResultFilter, triage_entry, triage_key
from slither.core.source_mapping.source_mapping import SourceMapping, Source
from slither.slithir.variables import Constant
from slither.utils.colors import red
from slither.utils.sarif import read_triage_info
from slither.utils.source_mapping import (
    get_all_implementations,
    get_definition,
    get_references,
    source_of,
)

logger = logging.getLogger("Slither")
logging.basicConfig()


class SlitherCore(Context):
    """
    Slither static analyzer
    """

    def __init__(self) -> None:
        super().__init__()

        self._filename: str | None = None
        self._raw_source_code: dict[str, str] = {}
        self._source_code_to_line: dict[str, list[str]] | None = None

        self._previous_results_filename: str = "slither.db.json"

        # TODO: add cli flag to set these variables
        self.sarif_input: str = "export.sarif"
        self.sarif_triage: str = "export.sarif.sarifexplorer"
        self._results_to_hide: list[dict[str, Any]] = []
        self._previous_results: list[dict[str, Any]] = []
        # Detector results go through this stage (slither.core.filtering)
        self._result_filter = ResultFilter()

        self._crytic_compile: CryticCompile | None = None

        self._generate_patches = False

        self._markdown_root = ""

        # If set to true, slither will not catch errors during parsing
        self._disallow_partial: bool = False
        self._skip_assembly: bool = False

        # Flag to enable warning about unused ignore comments
        self._warn_unused_ignores: bool = False

        self._compilation_units: list[SlitherCompilationUnit] = []

        self._contracts: list[Contract] = []
        self._contracts_derived: list[Contract] = []

        # Computed lazily by _compute_offsets_to_ref_impl_decl
        self._offsets_computed: bool = False
        self._offset_to_min_offset: dict[Filename, dict[int, set[int]]] = {}
        self._offset_to_objects: dict[Filename, dict[int, set[SourceMapping]]] = {}
        self._offset_to_references: dict[Filename, dict[int, set[Source]]] = {}
        self._offset_to_implementations: dict[Filename, dict[int, set[Source]]] = {}
        self._offset_to_definitions: dict[Filename, dict[int, set[Source]]] = {}

        # Line prefix is used during the source mapping generation
        # By default we generate file.sol#1
        # But we allow to alter this (ex: file.sol:1) for vscode integration
        self.line_prefix: str = "#"

        # Use by the echidna printer
        # If true, partial analysis is allowed
        self.no_fail = False

        # Use the faster context- and field-insensitive data dependency
        self.context_insensitive_data_dependency = False

        # Reentrancy: state-changing calls to addresses fixed at deployment, or set only by
        # privileged setters, can call back (only their views are trusted)
        self.reentrancy_untrusted_fixed_callees = False

    @property
    def compilation_units(self) -> list[SlitherCompilationUnit]:
        return list(self._compilation_units)

    def add_compilation_unit(self, compilation_unit: SlitherCompilationUnit):
        self._compilation_units.append(compilation_unit)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Contracts
    ###################################################################################
    ###################################################################################

    @property
    def contracts(self) -> list[Contract]:
        if not self._contracts:
            all_contracts = [
                compilation_unit.contracts for compilation_unit in self._compilation_units
            ]
            self._contracts = [item for sublist in all_contracts for item in sublist]
        return self._contracts

    @property
    def contracts_derived(self) -> list[Contract]:
        if not self._contracts_derived:
            all_contracts = [
                compilation_unit.contracts_derived for compilation_unit in self._compilation_units
            ]
            self._contracts_derived = [item for sublist in all_contracts for item in sublist]
        return self._contracts_derived

    def get_contract_from_name(self, contract_name: str | Constant) -> list[Contract]:
        """
            Return a contract from a name
        Args:
            contract_name (str): name of the contract
        Returns:
            Contract
        """
        contracts: list[Contract] = []
        for compilation_unit in self._compilation_units:
            contracts += compilation_unit.get_contract_from_name(contract_name)
        return contracts

    ###################################################################################
    ###################################################################################
    # region Source code
    ###################################################################################
    ###################################################################################

    @property
    def source_code(self) -> dict[str, str]:
        """{filename: source_code (str)}: source code"""
        return self._raw_source_code

    @property
    def filename(self) -> str | None:
        """str: Filename."""
        return self._filename

    @filename.setter
    def filename(self, filename: str):
        self._filename = filename

    def add_source_code(self, path: str) -> None:
        """
        :param path:
        :return:
        """
        if self.crytic_compile and path in self.crytic_compile.src_content:
            self.source_code[path] = self.crytic_compile.src_content[path]
        else:
            with open(path, encoding="utf8", newline="") as f:
                self.source_code[path] = f.read()

        self.parse_ignore_comments(path)

    @property
    def markdown_root(self) -> str:
        return self._markdown_root

    def print_functions(self, d: str):
        """
        Export all the functions to dot files
        """
        for compilation_unit in self._compilation_units:
            for c in compilation_unit.contracts:
                for f in c.functions:
                    f.cfg_to_dot(os.path.join(d, f"{c.name}.{f.name}.dot"))

    def _compute_offsets_from_thing(self, thing: SourceMapping) -> None:
        crytic_compile = self.crytic_compile
        assert crytic_compile is not None
        definition = get_definition(thing, crytic_compile)
        references = get_references(thing)
        implementations = get_all_implementations(thing, self.contracts)

        # Create the offset mapping
        for offset in range(definition.start, definition.end + 1):
            self._offset_to_min_offset[definition.filename][offset].add(definition.start)

        is_declared_function = (
            isinstance(thing, FunctionContract) and thing.contract_declarer == thing.contract
        )

        should_add_to_objects = (
            isinstance(thing, (TopLevel, Contract))
            or is_declared_function
            or (isinstance(thing, ContractLevel) and not isinstance(thing, FunctionContract))
        )

        if should_add_to_objects:
            self._offset_to_objects[definition.filename][definition.start].add(thing)

        self._offset_to_definitions[definition.filename][definition.start].add(definition)
        self._offset_to_implementations[definition.filename][definition.start].update(
            implementations
        )
        self._offset_to_references[definition.filename][definition.start] |= set(references)

        # For references
        should_add_to_objects = (
            isinstance(thing, TopLevel)
            or is_declared_function
            or (isinstance(thing, ContractLevel) and not isinstance(thing, FunctionContract))
        )

        for ref in references:
            for offset in range(ref.start, ref.end + 1):
                self._offset_to_min_offset[definition.filename][offset].add(ref.start)

            if should_add_to_objects:
                self._offset_to_objects[definition.filename][ref.start].add(thing)

            if is_declared_function:
                assert isinstance(thing, FunctionContract)
                contract_source_mapping = thing.contract.source_mapping
                assert contract_source_mapping is not None
                # Only show the nearest lexical definition for declared contract-level functions
                if contract_source_mapping.start < ref.start < contract_source_mapping.end:
                    self._offset_to_definitions[ref.filename][ref.start].add(definition)

            else:
                self._offset_to_definitions[ref.filename][ref.start].add(definition)

            self._offset_to_implementations[ref.filename][ref.start].update(implementations)
            self._offset_to_references[ref.filename][ref.start] |= set(references)

    def _declarations(self) -> Iterator[SourceMapping]:
        """The declarations that references point to (and the directives), in every unit."""
        for compilation_unit in self._compilation_units:
            for contract in compilation_unit.contracts:
                yield contract
                for function in contract.functions_declared:
                    yield function
                    yield from function.local_variables
                for modifier in contract.modifiers_declared:
                    yield modifier
                    yield from modifier.local_variables
                yield from contract.state_variables
                yield from contract.structures
                yield from contract.enums
                yield from contract.events
                yield from contract.type_aliases
            yield from compilation_unit.enums_top_level
            yield from compilation_unit.events_top_level
            yield from compilation_unit.functions_top_level
            yield from compilation_unit.structures_top_level
            yield from compilation_unit.variables_top_level
            yield from compilation_unit.type_aliases.values()
            yield from compilation_unit.custom_errors
            yield from compilation_unit.events_top_level
            yield from compilation_unit.import_directives
            yield from compilation_unit.pragma_directives

    def _compute_offsets_to_ref_impl_decl(self) -> None:
        self._offsets_computed = True
        self._offset_to_references = defaultdict(lambda: defaultdict(set))
        self._offset_to_definitions = defaultdict(lambda: defaultdict(set))
        self._offset_to_implementations = defaultdict(lambda: defaultdict(set))
        self._offset_to_objects = defaultdict(lambda: defaultdict(set))
        self._offset_to_min_offset = defaultdict(lambda: defaultdict(set))

        for thing in self._declarations():
            self._compute_offsets_from_thing(thing)

    def definition_files_referenced(self) -> dict[Filename, set[Filename]]:
        """For each file, the files declaring what its references point to: the files that
        offset_to_definitions resolves its reference offsets to, without building the offset
        index (a declared contract function counts only where it is visible lexically)."""
        files: dict[Filename, set[Filename]] = defaultdict(set)
        for thing in self._declarations():
            definition = source_of(thing).filename
            contract_source = None
            if isinstance(thing, FunctionContract) and thing.contract_declarer == thing.contract:
                contract_source = source_of(thing.contract)
            for ref in get_references(thing):
                if contract_source is not None and not (
                    contract_source.start < ref.start < contract_source.end
                ):
                    continue
                files[ref.filename].add(definition)
        return files

    T = TypeVar("T", Source, SourceMapping)

    def _get_offset(
        self, mapping: dict[Filename, dict[int, set[T]]], filename_str: str, offset: int
    ) -> set[T]:
        """Get the Source/SourceMapping referenced by the offset.

        For performance reasons, references are only stored once at the lowest offset.
        It uses the _offset_to_min_offset mapping to retrieve the correct offsets.
        As multiple definitions can be related to the same offset, we retrieve all of them.

        :param mapping: Mapping to search for (objects. references, ...)
        :param filename_str: Filename to consider
        :param offset: Look-up offset
        :raises IndexError: When the start offset is not found
        :return: The corresponding set of Source/SourceMapping
        """
        crytic_compile = self.crytic_compile
        assert crytic_compile is not None
        filename: Filename = crytic_compile.filename_lookup(filename_str)

        start_offsets = self._offset_to_min_offset[filename][offset]
        if not start_offsets:
            msg = f"Unable to find reference for offset {offset}"
            raise IndexError(msg)

        results: set[SlitherCore.T] = set()
        for start_offset in start_offsets:
            results |= mapping[filename][start_offset]

        return results

    def offset_to_references(self, filename_str: str, offset: int) -> set[Source]:
        if not self._offsets_computed:
            self._compute_offsets_to_ref_impl_decl()

        return self._get_offset(self._offset_to_references, filename_str, offset)

    def offset_to_implementations(self, filename_str: str, offset: int) -> set[Source]:
        if not self._offsets_computed:
            self._compute_offsets_to_ref_impl_decl()

        return self._get_offset(self._offset_to_implementations, filename_str, offset)

    def offset_to_definitions(self, filename_str: str, offset: int) -> set[Source]:
        if not self._offsets_computed:
            self._compute_offsets_to_ref_impl_decl()

        return self._get_offset(self._offset_to_definitions, filename_str, offset)

    def offset_to_objects(self, filename_str: str, offset: int) -> set[SourceMapping]:
        if not self._offsets_computed:
            self._compute_offsets_to_ref_impl_decl()

        return self._get_offset(self._offset_to_objects, filename_str, offset)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Filtering results
    ###################################################################################
    ###################################################################################

    @property
    def result_filter(self) -> ResultFilter:
        """The filtering stage every detector result goes through (slither.core.filtering)"""
        return self._result_filter

    def parse_ignore_comments(self, file: str) -> None:
        """Read the slither-disable comments of file"""
        assert self.crytic_compile is not None
        self._result_filter.ignore_comments.parse(self.crytic_compile, file)

    def has_ignore_comment(self, r: dict[str, Any]) -> bool:
        """True if a slither-disable comment ignores the result r"""
        crytic_compile = self.crytic_compile
        if crytic_compile is None:
            return False
        return self._result_filter.ignore_comments.ignores(crytic_compile, r)

    def valid_result(self, r: dict[str, Any]) -> bool:
        """True if the filtering stage keeps the result r (see slither.core.filtering)"""
        return self._result_filter.drop_reason(r) is None

    def load_previous_results(self) -> None:
        self.load_previous_results_from_sarif()

        filename = self._previous_results_filename
        try:
            if os.path.isfile(filename):
                with open(filename, encoding="utf8") as f:
                    self._previous_results = json.load(f)
        except json.decoder.JSONDecodeError:
            logger.error(red(f"Impossible to decode {filename}. Consider removing the file"))
        result_filter = self._result_filter
        previous = self._previous_results or []
        result_filter.triaged_ids.update(r["id"] for r in previous if "id" in r)
        result_filter.triaged_keys.update(r.get("triage_key") or triage_key(r) for r in previous)
        result_filter.previous_descriptions.update(
            r["description"] for r in previous if "description" in r
        )

    def load_previous_results_from_sarif(self) -> None:
        sarif = pathlib.Path(self.sarif_input)
        triage = pathlib.Path(self.sarif_triage)

        if not sarif.exists():
            return
        if not triage.exists():
            return

        triaged = read_triage_info(sarif, triage)

        self._result_filter.triaged_ids.update(triaged)

    def write_results_to_hide(self) -> None:
        if not self._results_to_hide:
            return
        filename = self._previous_results_filename
        with open(filename, "w", encoding="utf8") as f:
            results = self._results_to_hide + self._previous_results
            # Written without absolute paths, keyed by triage_key (crytic/slither#1138, #2300)
            json.dump([r if "triage_key" in r else triage_entry(r) for r in results], f)

    def save_results_to_hide(self, results: list[dict[str, Any]]) -> None:
        self._results_to_hide += results
        self.write_results_to_hide()

    def add_path_to_filter(self, path: str) -> None:
        """Drop the results with an element in a file matching the regular expression path"""
        self._result_filter.paths.add_filter(path)

    def add_path_to_include(self, path: str) -> None:
        """Keep only the results with an element in a file matching the regular expression
        path (or another included path)"""
        self._result_filter.paths.add_include(path)

    @property
    def warn_unused_ignores(self) -> bool:
        """Return True if warnings for unused ignore comments are enabled."""
        return self._warn_unused_ignores

    @warn_unused_ignores.setter
    def warn_unused_ignores(self, value: bool) -> None:
        self._warn_unused_ignores = value

    def get_unused_ignore_comments(self) -> list[dict[str, Any]]:
        """
        Get a list of slither-disable comments that were not used to suppress any findings.

        Returns:
            List of dicts with keys: file, line, comment_type, detectors, unused_detectors
        """
        return self._result_filter.unused_ignore_comments()

    # endregion
    ###################################################################################
    ###################################################################################
    # region Crytic compile
    ###################################################################################
    ###################################################################################

    @property
    def crytic_compile(self) -> CryticCompile | None:
        return self._crytic_compile

    # endregion
    ###################################################################################
    ###################################################################################
    # region Format
    ###################################################################################
    ###################################################################################

    @property
    def generate_patches(self) -> bool:
        return self._generate_patches

    @generate_patches.setter
    def generate_patches(self, p: bool):
        self._generate_patches = p

    # endregion
    ###################################################################################
    ###################################################################################
    # region Internals
    ###################################################################################
    ###################################################################################

    @property
    def disallow_partial(self) -> bool:
        """
        Return true if partial analyses are disallowed
        For example, codebase with duplicate names will lead to partial analyses

        :return:
        """
        return self._disallow_partial

    @property
    def skip_assembly(self) -> bool:
        return self._skip_assembly

    @property
    def show_ignore_findings(self) -> bool:
        return self._result_filter.show_ignored_findings

    # endregion
