from itertools import chain

from crytic_compile.utils.naming import Filename

from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification, Output
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.scope.scope import FileScope
from slither.core.declarations.structure_top_level import StructureTopLevel
from slither.core.variables.top_level_variable import TopLevelVariable


class UnusedImport(AbstractDetector):
    """
    Detector unused imports.
    """

    ARGUMENT = "unused-import"
    HELP = "Detects unused imports"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#unused-imports"

    WIKI_TITLE = "Unused Imports"
    WIKI_DESCRIPTION = "Importing a file that is not used in the contract likely indicates a mistake. The import should be removed until it is needed."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
    ```solidity
    import {A} from "./A.sol";
    contract B {}
    ```
    B either should import from A and it was forgotten or the import is not needed and should be removed.
    """
    # endregion wiki_exploit_scenario
    WIKI_RECOMMENDATION = (
        "Remove the unused import. If the import is needed later, it can be added back."
    )

    @staticmethod
    def _is_import_container(scope: FileScope) -> bool:
        """
        Returns True if a given file (provided as a `FileScope` object) contains only `import` directives (and pragmas).
        Such a file doesn't need the imports it contains, but its purpose is to aggregate certain correlated imports.
        """
        # Contract-level structures (stored here by the Vyper parser) belong to a contract.
        top_level_structures = (
            st for st in scope.structures.values() if isinstance(st, StructureTopLevel)
        )
        top_level_variables = (
            v for v in scope.variables.values() if isinstance(v, TopLevelVariable)
        )
        declarations = chain(
            scope.contracts.values(),
            scope.custom_errors,
            scope.enums.values(),
            scope.functions,
            top_level_structures,
            scope.using_for_directives,
            top_level_variables,
        )
        if any(d.file_scope == scope for d in declarations):
            return False
        return not any(
            ct.source_mapping and ct.source_mapping.filename == scope.filename
            for ct in scope.type_aliases.values()
        )

    def _is_import_used(
        self, unit: SlitherCompilationUnit, filename: Filename, imported: str
    ) -> bool:
        imported_path = unit.crytic_compile.filename_lookup(imported)
        return any(
            ref.filename == filename
            for refs in self.slither._offset_to_references[imported_path].values()
            for ref in refs
        )

    def _unused_imports(
        self, unit: SlitherCompilationUnit, filename: Filename, current_scope: FileScope
    ) -> list[str]:
        unused_list = []
        for i in current_scope.imports:
            # `scope.imports` contains all transitive imports so we need to filter out imports not explicitly imported in the file.
            # Otherwise, we would recommend removing an import that is used by a leaf contract and cause compilation errors.
            if i.scope != current_scope:
                continue

            # If a scope doesn't define any contract, function, etc., it is an import container.
            # The second case accounts for importing from an import container as a reference will only be in the definition's file.
            if self._is_import_container(i.scope) or self._is_import_container(
                unit.get_scope(i.filename)
            ):
                continue

            if self._is_import_used(unit, filename, i.filename):
                continue

            source_mapping = i.source_mapping
            if source_mapping is None:
                unused_list.append(i.filename)
            else:
                unused_list.append(f"{source_mapping.content} ({source_mapping})")
        return unused_list

    def _detect(self) -> list[Output]:
        results: list[Output] = []
        # This is computed lazily and then memoized so we need to trigger the computation.
        self.slither._compute_offsets_to_ref_impl_decl()

        for unit in self.slither.compilation_units:
            for filename, current_scope in unit.scopes.items():
                # Skip files that are dependencies
                if unit.crytic_compile.is_dependency(filename.absolute):
                    continue

                unused_list = self._unused_imports(unit, filename, current_scope)
                if not unused_list:
                    continue

                info = [f"The following unused import(s) in {filename.used} should be removed:"]
                for unused in unused_list:
                    info += ["\n\t-", unused, "\n"]
                results.append(self.generate_result(info))

        return results
