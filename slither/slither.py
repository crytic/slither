import logging
from typing import Any

from crytic_compile import CryticCompile, InvalidCompilation
from crytic_compile.compilation_unit import CompilationUnit


from slither.core.filtering import changed_lines
from slither.solc_parsing.compiler_output import solc_json_platform_for
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.slither_core import SlitherCore
from slither.slithir.text.builder import SLITHIR_EXTENSION, load_slithir_file
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.exceptions import SlitherError
from slither.printers.abstract_printer import AbstractPrinter
from slither.solc_parsing.slither_compilation_unit_solc import SolidityCompilationUnit
from slither.vyper_parsing.compilation import vyper_platform_for
from slither.vyper_parsing.vyper_compilation_unit import VyperCompilationUnit
from slither.utils.myprettytable import table_options
from slither.utils.output import JsonDict
from slither.pipeline import SOLIDITY_PIPELINE, VYPER_PIPELINE, run_pipeline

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
            filter_paths (list(str)): regular expressions of the files whose results are
                dropped (default []; see slither.core.filtering)
            include_paths (list(str)): regular expressions of the files whose results are
                kept, all others dropped; overrides filter_paths (default [])
            diff (str): a git revision; keep only the results with an element on a line changed
                since it (default None; set result_filter.diff_lines for other line ranges)
            show_ignored_findings (bool): keep the results that slither-disable comments, the
                triage database or exclude_dependencies drop (default false)
            triage_mode (bool): if true, switch to triage mode (default false)
            exclude_dependencies (bool): if true, exclude results that are only related to dependencies
            generate_patches (bool): if true, patches are generated (json output only)
            change_line_prefix (str): Change the line prefix (default #)
                for the displayed source codes (i.e. file.sol#1).
            verify_ir (bool): check the IR after the passes building it (slither.pipeline);
                also on with the environment variable SLITHER_VERIFY_IR=1

        """
        super().__init__()

        self._disallow_partial: bool = kwargs.get("disallow_partial", False)
        self._skip_assembly: bool = kwargs.get("skip_assembly", False)
        self.result_filter.show_ignored_findings = kwargs.get("show_ignored_findings", False)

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

        self._parsers: list[SolidityCompilationUnit | VyperCompilationUnit] = []
        if isinstance(target, str) and target.endswith(SLITHIR_EXTENSION):
            # SlithIR text: no compilation, the IR is loaded as it is written
            self.filename = target
            load_slithir_file(target, core=self)
        else:
            self._compile(target, kwargs)

        if kwargs.get("generate_patches", False):
            self.generate_patches = True

        self._markdown_root = kwargs.get("markdown_root", "")

        self._detectors: list[AbstractDetector] = []
        self._printers: list[AbstractPrinter] = []

        for path in kwargs.get("filter_paths") or []:
            self.add_path_to_filter(path)
        for path in kwargs.get("include_paths") or []:
            self.add_path_to_include(path)
        self.result_filter.exclude_dependencies = kwargs.get("exclude_dependencies", False)
        if kwargs.get("diff"):
            self.result_filter.diff_lines = changed_lines(kwargs["diff"])

        triage_mode: bool = bool(kwargs.get("triage_mode", False))
        triage_database = kwargs.get("triage_database", "slither.db.json")
        self._triage_mode = triage_mode
        self._previous_results_filename = triage_database

        self.context_insensitive_data_dependency = kwargs.get(
            "context_insensitive_data_dependency", False
        )
        self.reentrancy_untrusted_fixed_callees = kwargs.get(
            "reentrancy_untrusted_fixed_callees", False
        )

        # Used in inheritance-graph printer
        self.include_interfaces = kwargs.get("include_interfaces", False)
        # Table rows the printers keep (a regex any cell matches) and whether they are sorted
        self.printer_filter: str | None = kwargs.get("printer_filter")
        self.printer_sort: bool = kwargs.get("printer_sort", False)

        self._run_pipelines(kwargs)

    def _run_pipelines(self, kwargs: dict[str, Any]) -> None:
        """Build the IR of each compilation unit (slither.pipeline)"""
        options = {
            # skip_analyze (tests only): stop before the IR
            "stop_before": "ir" if kwargs.get("skip_analyze", False) else None,
            "no_fail": self.no_fail,
            "verify": kwargs.get("verify_ir", False),
        }
        solidity = [p for p in self._parsers if isinstance(p, SolidityCompilationUnit)]
        run_pipeline(SOLIDITY_PIPELINE, solidity, **options)
        vyper = [p for p in self._parsers if isinstance(p, VyperCompilationUnit)]
        run_pipeline(VYPER_PIPELINE, vyper, **options)

    def _compile(self, target: str | CryticCompile, kwargs: dict[str, Any]) -> None:
        try:
            if isinstance(target, CryticCompile):
                crytic_compile = target
            else:
                crytic_compile = CryticCompile(
                    vyper_platform_for(target, kwargs)
                    or solc_json_platform_for(target, kwargs)
                    or target,
                    **kwargs,
                )
            self._crytic_compile = crytic_compile
            self.result_filter.crytic_compile = crytic_compile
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
                self._parsers.append(VyperCompilationUnit(compilation_unit_slither))
            else:
                self._parsers.append(SolidityCompilationUnit(compilation_unit_slither))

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
        from slither.detectors.scope import visit_shared
        from slither.utils.timing import PhaseTimer

        timer = PhaseTimer.get()

        self.load_previous_results()
        applicable = [d for d in self._detectors if d._is_applicable_detector()]
        for d in applicable:
            d.require_analyses()
        # The detectors sharing a traversal scope visit it together, per compilation unit
        for unit in self.compilation_units:
            scoped = [d for d in applicable if d.compilation_unit is unit and d.SCOPE]
            for d, visited in visit_shared(unit, scoped).items():
                d._visited = visited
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
        from slither.utils.timing import PhaseTimer

        timer = PhaseTimer.get()
        if self._crytic_compile is not None:
            target = self._crytic_compile.target
        else:
            target = self.filename or ""
        outputs: list[JsonDict] = []
        with table_options(self.printer_filter, self.printer_sort):
            for p in self._printers:
                for analysis in p.ANALYSES:
                    p.compilation_unit.analyses.get(analysis)
                with timer.phase(f"printer:{p.ARGUMENT}"):
                    outputs.append(p.output(target).data)
        return outputs

    @property
    def triage_mode(self) -> bool:
        return self._triage_mode
