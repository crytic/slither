import re
from itertools import chain

from crytic_compile.utils.naming import Filename

from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification, Output
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.scope.scope import FileScope
from slither.core.declarations.import_directive import Import
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.declarations.structure_top_level import StructureTopLevel
from slither.core.variables.top_level_variable import TopLevelVariable


_INHERITDOC = re.compile(r"@inheritdoc\s+([A-Za-z_$][A-Za-z0-9_$]*)")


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
    WIKI_DESCRIPTION = (
        "Importing a file that is not used in the contract likely indicates a mistake. The "
        "import should be removed until it is needed. An import is used when the file "
        "references a declaration it brings into scope (`@inheritdoc` tags included), or "
        "when a file importing this one "
        "uses such a declaration only through it. A file that uses none of its imports "
        "gathers them for its importers and is not reported."
    )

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

    def _referenced_files(self, filename: Filename) -> set[Filename]:
        """Files holding the definitions that filename references."""
        return self._definition_files.get(filename, set())

    def _documented_files(self, filename: Filename, scope: FileScope) -> set[Filename]:
        """Files declaring the contracts that `@inheritdoc` tags of filename name: solc
        resolves the tag in the file's scope, so the import bringing it in is needed."""
        source = self.slither.source_code.get(filename.absolute, "")
        files: set[Filename] = set()
        for name in _INHERITDOC.findall(source):
            contract = scope.contracts.get(name)
            if contract is not None and contract.source_mapping is not None:
                files.add(contract.source_mapping.filename)
        return files

    @staticmethod
    def _visible_files(unit: SlitherCompilationUnit, imported: Filename) -> set[Filename]:
        """Files whose declarations an import of imported brings into scope: imported and
        everything it imports, transitively."""
        scope = unit.scopes.get(imported)
        if scope is None:
            return {imported}
        return {imported} | {unit.crytic_compile.filename_lookup(i.filename) for i in scope.imports}

    @staticmethod
    def _declaration_files(scope: FileScope, names: list[str]) -> set[Filename] | None:
        """Files declaring the top-level declarations named names visible in scope, or None
        if one of them is not found."""
        declarations: list[SourceMapping] = [
            *scope.contracts.values(),
            *scope.structures.values(),
            *scope.enums.values(),
            *scope.type_aliases.values(),
            *scope.variables.values(),
            *scope.functions,
            *scope.custom_errors,
            *scope.events,
        ]
        files: set[Filename] = set()
        for name in names:
            named = [
                d.source_mapping.filename
                for d in declarations
                if getattr(d, "name", None) == name and d.source_mapping is not None
            ]
            if not named:
                return None
            files.update(named)
        return files

    def _provided_files(self, unit: SlitherCompilationUnit, directive: Import) -> set[Filename]:
        """Files whose declarations directive brings into scope."""
        imported = unit.crytic_compile.filename_lookup(directive.filename)
        scope = unit.scopes.get(imported)
        if directive.symbols and scope is not None:
            files = self._declaration_files(scope, directive.symbols)
            if files is not None:
                return files
        return self._visible_files(unit, imported)

    @staticmethod
    def _direct_imports(unit: SlitherCompilationUnit, scope: FileScope) -> list[Filename]:
        return [
            unit.crytic_compile.filename_lookup(i.filename)
            for i in scope.imports
            if i.scope == scope
        ]

    def _is_reexported(
        self, unit: SlitherCompilationUnit, filename: Filename, provided: set[Filename]
    ) -> bool:
        """Whether a file importing filename uses a declaration of provided that only its
        import of filename brings into scope."""
        for importer, scope in unit.scopes.items():
            imports = self._direct_imports(unit, scope)
            if filename not in imports:
                continue
            elsewhere = {importer}
            for other in imports:
                if other != filename:
                    elsewhere |= self._visible_files(unit, other)
            if (self._referenced_files(importer) & provided) - elsewhere:
                return True
        return False

    def _is_import_used(
        self, unit: SlitherCompilationUnit, filename: Filename, directive: Import
    ) -> bool:
        """An import is used when the importing file references a declaration it brings into
        scope, or re-exports one to a file that imports the importing file."""
        provided = self._provided_files(unit, directive)
        if self._referenced_files(filename) & provided:
            return True
        if self._documented_files(filename, directive.scope) & provided:
            return True
        return self._is_reexported(unit, filename, provided)

    def _unused_imports(
        self, unit: SlitherCompilationUnit, filename: Filename, current_scope: FileScope
    ) -> list[tuple[str, Import]]:
        """The unused imports of the file, as they are reported, with their directives"""
        unused_list: list[tuple[str, Import]] = []
        direct = 0
        for i in current_scope.imports:
            # `scope.imports` contains all transitive imports so we need to filter out imports not explicitly imported in the file.
            # Otherwise, we would recommend removing an import that is used by a leaf contract and cause compilation errors.
            if i.scope != current_scope:
                continue
            direct += 1

            # If a scope doesn't define any contract, function, etc., it is an import container.
            # The second case accounts for importing from an import container as a reference will only be in the definition's file.
            if self._is_import_container(i.scope) or self._is_import_container(
                unit.get_scope(i.filename)
            ):
                continue

            if self._is_import_used(unit, filename, i):
                continue

            source_mapping = i.source_mapping
            if source_mapping is None:
                unused_list.append((i.filename, i))
            else:
                unused_list.append((f"{source_mapping.content} ({source_mapping})", i))
        # A file using none of its imports gathers them for its importers (solady's Milady.sol
        # imports the whole library next to a few constants)
        if len(unused_list) == direct:
            return []
        # scope.imports is a set: sort for a deterministic report
        return sorted(unused_list, key=lambda unused: unused[0])

    def _detect(self) -> list[Output]:
        results: list[Output] = []
        # IR built without sources (slithir.text) has no import directives, nor the
        # crytic-compile project the reference offsets are computed from
        if not any(unit.import_directives for unit in self.slither.compilation_units):
            return results
        self._definition_files = self.slither.definition_files_referenced()

        for unit in self.slither.compilation_units:
            for filename, current_scope in unit.scopes.items():
                # Skip files that are dependencies
                if unit.crytic_compile.is_dependency(filename.absolute):
                    continue

                unused_list = self._unused_imports(unit, filename, current_scope)
                if not unused_list:
                    continue

                info = [f"The following unused import(s) in {filename.used} should be removed:"]
                for text, _ in unused_list:
                    info += ["\n\t-", text, "\n"]
                result = self.generate_result(info)
                # The directives are the elements, so that path filters and slither-disable
                # comments apply; the description and id are those of the text
                for _, directive in unused_list:
                    if directive.source_mapping is not None:
                        result.add_import(directive)
                results.append(result)

        return results
