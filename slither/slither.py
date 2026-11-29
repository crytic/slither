import logging
from typing import Any

from crytic_compile import CryticCompile, InvalidCompilation
from crytic_compile.compilation_unit import CompilationUnit


from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.slither_core import SlitherCore
from slither.slithir.text.builder import SLITHIR_EXTENSION, load_slithir_file
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.exceptions import SlitherError
from slither.printers.abstract_printer import AbstractPrinter
from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc
from slither.vyper_parsing.compilation import vyper_platform_for
from slither.vyper_parsing.vyper_compilation_unit import VyperCompilationUnit
from slither.utils.output import JsonDict, Output

logger = logging.getLogger("Slither")
logging.basicConfig()

logger_detector = logging.getLogger("Detectors")
logger_printer = logging.getLogger("Printers")


def _unparsable_reason(compilation_unit: CompilationUnit) -> str | None:
    """Why Slither cannot parse this crytic-compile unit, or None if it can."""
    compiler = compilation_unit.compiler_version.compiler
    if compiler not in ("solc", "vyper"):
        return f"Slither analyzes Solidity and Vyper only, not {compiler} output"
    # crytic-compile before the Yul fix labels Yul units vyper; they have no AST
    if compiler == "vyper" and not any(
        "ast" in source_unit.ast for source_unit in compilation_unit.source_units.values()
    ):
        return "the vyper output has no AST (is it a Yul unit labeled vyper?)"
    return None


def _check_common_things(
    thing_name: str,
    cls: type,
    base_cls: type,
    instances_list: list[AbstractDetector] | list[AbstractPrinter],
) -> None:
    if not issubclass(cls, base_cls) or cls is base_cls:
        raise SlitherError(
            f"You can't register {cls!r} as a {thing_name}. You need to pass a class that inherits from {base_cls.__name__}"
        )

    if any(type(obj) is cls for obj in instances_list):
        raise SlitherError(f"You can't register {cls!r} twice.")


class Slither(SlitherCore):
    def __init__(self, target: str | CryticCompile, **kwargs) -> None:
        """
        Args:
            target (str | CryticCompile)
        Keyword Args:
            solc (str): solc binary location (default 'solc')
            disable_solc_warnings (bool): True to disable solc warnings (default false)
            solc_args (str): solc arguments (default '')
            ast_format (str): ast format (default '--ast-compact-json')
            filter_paths (list(str)): list of path to filter (default [])
            triage_mode (bool): if true, switch to triage mode (default false)
            exclude_dependencies (bool): if true, exclude results that are only related to dependencies
            generate_patches (bool): if true, patches are generated (json output only)
            change_line_prefix (str): Change the line prefix (default #)
                for the displayed source codes (i.e. file.sol#1).

        """
        super().__init__()

        self._disallow_partial: bool = kwargs.get("disallow_partial", False)
        self._skip_assembly: bool = kwargs.get("skip_assembly", False)
        self._show_ignored_findings: bool = kwargs.get("show_ignored_findings", False)

        self.line_prefix = kwargs.get("change_line_prefix", "#")

        # Indicate if Codex related features should be used
        self.codex_enabled = kwargs.get("codex", False)
        self.codex_contracts = kwargs.get("codex_contracts", "all")
        self.codex_model = kwargs.get("codex_model", "text-davinci-003")
        self.codex_temperature = kwargs.get("codex_temperature", 0)
        self.codex_max_tokens = kwargs.get("codex_max_tokens", 300)
        self.codex_log = kwargs.get("codex_log", False)
        self.codex_organization: str | None = kwargs.get("codex_organization")

        self.no_fail = kwargs.get("no_fail", False)

        self._parsers: list[SlitherCompilationUnitSolc | VyperCompilationUnit] = []
        if isinstance(target, str) and target.endswith(SLITHIR_EXTENSION):
            # SlithIR text: no compilation, the IR is loaded as it is written
            self.filename = target
            load_slithir_file(target, core=self)
        else:
            self._compile_and_parse(target, kwargs)

        if kwargs.get("generate_patches", False):
            self.generate_patches = True

        self._markdown_root = kwargs.get("markdown_root", "")

        self._detectors: list[AbstractDetector] = []
        self._printers: list[AbstractPrinter] = []

        filter_paths = kwargs.get("filter_paths", [])
        for p in filter_paths:
            self.add_path_to_filter(p)

        include_paths = kwargs.get("include_paths", [])
        for p in include_paths:
            self.add_path_to_include(p)

        self._exclude_dependencies = kwargs.get("exclude_dependencies", False)

        triage_mode: bool = bool(kwargs.get("triage_mode", False))
        triage_database = kwargs.get("triage_database", "slither.db.json")
        self._triage_mode = triage_mode
        self._previous_results_filename = triage_database

        self.context_insensitive_data_dependency = kwargs.get(
            "context_insensitive_data_dependency", False
        )

        printers_to_run = kwargs.get("printers_to_run", "")
        if printers_to_run == "echidna":
            self.skip_data_dependency = True

        # Used in inheritance-graph printer
        self.include_interfaces = kwargs.get("include_interfaces", False)

        self._init_parsing_and_analyses(kwargs.get("skip_analyze", False))

    def _compile_and_parse(self, target: str | CryticCompile, kwargs: dict[str, Any]) -> None:
        try:
            if isinstance(target, CryticCompile):
                crytic_compile = target
            else:
                crytic_compile = CryticCompile(
                    vyper_platform_for(target, kwargs) or target, **kwargs
                )
            self._crytic_compile = crytic_compile
        except InvalidCompilation as e:
            raise SlitherError(f"Invalid compilation: \n{e!s}")
        for compilation_unit in crytic_compile.compilation_units.values():
            reason = _unparsable_reason(compilation_unit)
            if reason is not None:
                files = ", ".join(sorted(f.short for f in compilation_unit.filenames))
                logger.warning(
                    f"Skipping compilation unit {compilation_unit.unique_id}: {reason} "
                    f"(files: {files})"
                )
                continue
            compilation_unit_slither = SlitherCompilationUnit(self, compilation_unit)
            self._compilation_units.append(compilation_unit_slither)
            if compilation_unit_slither.is_vyper:
                self._parse_vyper_unit(compilation_unit_slither, compilation_unit)
            else:
                self._parse_solidity_unit(compilation_unit_slither, compilation_unit)

    def _parse_vyper_unit(
        self, compilation_unit_slither: SlitherCompilationUnit, compilation_unit: CompilationUnit
    ) -> None:
        vyper_parser = VyperCompilationUnit(compilation_unit_slither)
        for path, ast in compilation_unit.asts.items():
            vyper_parser.parse_module(ast["ast"], path, ast.get("layout"))
        self._parsers.append(vyper_parser)

    def _parse_solidity_unit(
        self, compilation_unit_slither: SlitherCompilationUnit, compilation_unit: CompilationUnit
    ) -> None:
        assert compilation_unit_slither.is_solidity
        sol_parser = SlitherCompilationUnitSolc(compilation_unit_slither)
        self._parsers.append(sol_parser)
        for path, ast in compilation_unit.asts.items():
            sol_parser.parse_top_level_items(ast, path)
            self.add_source_code(path)

        for contract in sol_parser._underlying_contract_to_parser:
            if contract.name.startswith("SlitherInternalTopLevelContract"):
                raise SlitherError(
                    # region multi-line-string
                    """Your codebase has a contract named 'SlitherInternalTopLevelContract'.
        Please rename it, this name is reserved for Slither's internals"""
                    # endregion multi-line
                )
            sol_parser._contracts_by_id[contract.id] = contract
            sol_parser._compilation_unit.contracts.append(contract)

        sol_parser.resolve_names()

    def _init_parsing_and_analyses(self, skip_analyze: bool) -> None:
        from slither.utils.timing import PhaseTimer

        timer = PhaseTimer.get()

        for parser in self._parsers:
            try:
                with timer.phase("parse_contracts"):
                    parser.parse_contracts()
            except Exception as e:
                if self.no_fail:
                    continue
                raise e

        # skip_analyze is only used for testing
        if not skip_analyze:
            for parser in self._parsers:
                try:
                    with timer.phase("analyze_contracts"):
                        parser.analyze_contracts()
                except Exception as e:
                    if self.no_fail:
                        continue
                    raise e

    @property
    def detectors(self) -> list[AbstractDetector]:
        return self._detectors

    @property
    def detectors_high(self) -> list[AbstractDetector]:
        return [d for d in self.detectors if d.IMPACT == DetectorClassification.HIGH]

    @property
    def detectors_medium(self) -> list[AbstractDetector]:
        return [d for d in self.detectors if d.IMPACT == DetectorClassification.MEDIUM]

    @property
    def detectors_low(self) -> list[AbstractDetector]:
        return [d for d in self.detectors if d.IMPACT == DetectorClassification.LOW]

    @property
    def detectors_informational(self) -> list[AbstractDetector]:
        return [d for d in self.detectors if d.IMPACT == DetectorClassification.INFORMATIONAL]

    @property
    def detectors_optimization(self) -> list[AbstractDetector]:
        return [d for d in self.detectors if d.IMPACT == DetectorClassification.OPTIMIZATION]

    def register_detector(self, detector_class: type[AbstractDetector]) -> None:
        """
        :param detector_class: Class inheriting from `AbstractDetector`.
        """
        _check_common_things("detector", detector_class, AbstractDetector, self._detectors)

        for compilation_unit in self.compilation_units:
            instance = detector_class(compilation_unit, self, logger_detector)
            self._detectors.append(instance)

    def unregister_detector(self, detector_class: type[AbstractDetector]) -> None:
        """
        :param detector_class: Class inheriting from `AbstractDetector`.
        """

        for obj in self._detectors:
            if isinstance(obj, detector_class):
                self._detectors.remove(obj)
                return

    def register_printer(self, printer_class: type[AbstractPrinter]) -> None:
        """
        :param printer_class: Class inheriting from `AbstractPrinter`.
        """
        _check_common_things("printer", printer_class, AbstractPrinter, self._printers)
        for compilation_unit in self.compilation_units:
            instance = printer_class(compilation_unit, self, logger_printer)
            self._printers.append(instance)

    def unregister_printer(self, printer_class: type[AbstractPrinter]) -> None:
        """
        :param printer_class: Class inheriting from `AbstractPrinter`.
        """

        for obj in self._printers:
            if isinstance(obj, printer_class):
                self._printers.remove(obj)
                return

    def run_detectors(self) -> list[list[dict[str, Any]]]:
        """
        :return: List of registered detectors results (one list per detector).
        """
        from slither.utils.timing import PhaseTimer

        timer = PhaseTimer.get()

        self.load_previous_results()
        results: list[list[dict[str, Any]]] = []
        for d in self._detectors:
            with timer.phase(f"detector:{d.ARGUMENT}"):
                results.append(d.detect())

        self.write_results_to_hide()
        return results

    def run_printers(self) -> list[JsonDict]:
        """
        :return: List of registered printers outputs (Output.data).
        """

        if self._crytic_compile is not None:
            target = self._crytic_compile.target
        else:
            target = self.filename or ""
        return [p.output(target).data for p in self._printers]

    @property
    def triage_mode(self) -> bool:
        return self._triage_mode
