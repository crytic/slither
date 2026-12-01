#!/usr/bin/env python3

import argparse
import cProfile
import json
import gc
import hashlib
import logging
import os
import pstats
import sys
import traceback
from importlib import metadata
from typing import Any, NoReturn, TypeVar
from collections.abc import Iterable, Sequence

from crytic_compile import cryticparser, CryticCompile, InvalidCompilation
from crytic_compile.platform.etherscan import SUPPORTED_NETWORK
from crytic_compile.platform.standard import generate_standard_export

from slither.detectors import all_detectors
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.exceptions import SlitherException
from slither.printers import all_printers
from slither.printers.abstract_printer import AbstractPrinter
from slither.slithir.text.builder import SLITHIR_EXTENSION
from slither.slither import Slither
from slither.utils.colors import red, set_colorization_enabled
from slither.utils.command_line import (
    DEFAULT_JSON_OUTPUT_TYPES,
    JSON_OUTPUT_TYPES,
    FailOnLevel,
    check_and_sanitize_markdown_root,
    defaults_flag_in_config,
    output_detectors,
    output_detectors_json,
    output_printers,
    output_printers_json,
    output_results_to_markdown,
    output_to_markdown,
    output_wiki,
    read_config_file,
)
from slither.utils.output import (
    ZIP_TYPES_ACCEPTED,
    JsonDict,
    output_to_json,
    output_to_sarif,
    output_to_zip,
    set_exclude_location,
)
from slither.utils.output_capture import StandardOutputCapture
from slither.vyper_parsing.compilation import compile_targets


logging.basicConfig()
logger = logging.getLogger("Slither")


###################################################################################
###################################################################################
# region Process functions
###################################################################################
###################################################################################


def process_single(
    target: str | CryticCompile,
    args: argparse.Namespace,
    detector_classes: list[type[AbstractDetector]],
    printer_classes: list[type[AbstractPrinter]],
) -> tuple[Slither, list[dict[str, Any]], list[JsonDict], int]:
    """
    The core high-level code for running Slither static analysis.

    Returns:
        list(result), int: Result list and number of contracts analyzed
    """
    ast = "--ast-compact-json"
    if args.legacy_ast:
        ast = "--ast-json"
    slither = Slither(target, ast_format=ast, **vars(args))

    if args.sarif_input:
        slither.sarif_input = args.sarif_input
    if args.sarif_triage:
        slither.sarif_triage = args.sarif_triage

    # Enable unused ignore tracking if requested
    if args.warn_unused_ignores:
        slither.warn_unused_ignores = True

    return _process(slither, detector_classes, printer_classes, args.warn_unused_ignores)


def _unseen(results: list[dict[str, Any]], seen_ids: set[str]) -> list[dict[str, Any]]:
    unseen = []
    for result in results:
        if result["id"] not in seen_ids:
            seen_ids.add(result["id"])
            unseen.append(result)
    return unseen


def process_all(
    target: str,
    args: argparse.Namespace,
    detector_classes: list[type[AbstractDetector]],
    printer_classes: list[type[AbstractPrinter]],
) -> tuple[list[Slither], list[dict[str, Any]], list[JsonDict], int]:
    compilations = compile_targets(target, vars(args))
    slither_instances: list[Slither] = []
    results_detectors = []
    results_printers = []
    analyzed_contracts_count = 0
    # Code shared by several compilations (a Vyper module and its importers, a library) is
    # analyzed with each of them: a finding is reported once
    seen_ids: set[str] = set()
    for compilation in compilations:
        (
            slither,
            current_results_detectors,
            current_results_printers,
            current_analyzed_count,
        ) = process_single(compilation, args, detector_classes, printer_classes)
        results_detectors.extend(_unseen(current_results_detectors, seen_ids))
        results_printers.extend(current_results_printers)
        slither_instances.append(slither)
        analyzed_contracts_count += current_analyzed_count
    return (
        slither_instances,
        results_detectors,
        results_printers,
        analyzed_contracts_count,
    )


def _process(
    slither: Slither,
    detector_classes: list[type[AbstractDetector]],
    printer_classes: list[type[AbstractPrinter]],
    warn_unused_ignores: bool = False,
) -> tuple[Slither, list[dict[str, Any]], list[JsonDict], int]:
    for detector_cls in detector_classes:
        slither.register_detector(detector_cls)

    for printer_cls in printer_classes:
        slither.register_printer(printer_cls)

    analyzed_contracts_count = len(slither.contracts)

    results_detectors: list[dict[str, Any]] = []
    results_printers: list[JsonDict] = []

    if not printer_classes:
        detector_resultss = slither.run_detectors()
        detector_resultss = [x for x in detector_resultss if x]  # remove empty results
        detector_results = [item for sublist in detector_resultss for item in sublist]  # flatten
        results_detectors.extend(detector_results)

        # Report unused ignore comments if enabled
        if warn_unused_ignores:
            unused_ignores = slither.get_unused_ignore_comments()
            for unused in unused_ignores:
                comment_type = unused["comment_type"]
                if comment_type == "next-line":
                    directive = "slither-disable-next-line"
                else:
                    directive = f"slither-disable-{comment_type}"
                unused_dets = ",".join(unused["unused_detectors"])
                logger.warning(
                    f"Unused {directive} directive for {unused_dets} at "
                    f"{unused['file']}#{unused['line']}"
                )
            # Add unused ignores to JSON output for structured output support
            if unused_ignores:
                # Results are deduplicated across compilation units by id
                ignores_id = hashlib.sha3_256(
                    json.dumps(unused_ignores, sort_keys=True).encode("utf8")
                ).hexdigest()
                results_detectors.append(
                    {
                        "id": ignores_id,
                        "check": "unused-ignore-directive",
                        "impact": "Informational",
                        "confidence": "High",
                        "description": f"Found {len(unused_ignores)} unused slither-disable directive(s)",
                        "elements": [],
                        "unused_ignores": unused_ignores,
                    }
                )

    else:
        printer_results = slither.run_printers()
        printer_results = [x for x in printer_results if x]  # remove empty results
        results_printers.extend(printer_results)

    return slither, results_detectors, results_printers, analyzed_contracts_count


# endregion
###################################################################################
###################################################################################

# region Detectors and printers
###################################################################################
###################################################################################


_PluginClass = TypeVar("_PluginClass", AbstractDetector, AbstractPrinter)


def _checked_plugin_classes[PluginClass: (AbstractDetector, AbstractPrinter)](
    entry_point: metadata.EntryPoint, classes: Iterable[object], base: type[PluginClass]
) -> list[type[PluginClass]]:
    """Check that a plugin returned subclasses of base (a list, a tuple, ...)"""
    checked: list[type[PluginClass]] = []
    for cls in classes:
        if not (isinstance(cls, type) and issubclass(cls, base)):
            raise ValueError(
                f"Error when loading plugin {entry_point}, {cls} is not a {base.__name__}"
            )
        checked.append(cls)
    return checked


def _plugin_detectors_and_printers() -> tuple[
    list[type[AbstractDetector]], list[type[AbstractPrinter]]
]:
    """Detectors and printers of the installed plugins (slither_analyzer.plugin entry points)"""
    detectors: list[type[AbstractDetector]] = []
    printers: list[type[AbstractPrinter]] = []
    for entry_point in metadata.entry_points(group="slither_analyzer.plugin"):
        make_plugin = entry_point.load()
        plugin_detectors, plugin_printers = make_plugin()
        detectors += _checked_plugin_classes(entry_point, plugin_detectors, AbstractDetector)
        printers += _checked_plugin_classes(entry_point, plugin_printers, AbstractPrinter)
    return detectors, printers


def get_detectors_and_printers() -> tuple[
    list[type[AbstractDetector]], list[type[AbstractPrinter]]
]:
    detectors_: list[object] = [getattr(all_detectors, name) for name in dir(all_detectors)]
    detectors = [d for d in detectors_ if isinstance(d, type) and issubclass(d, AbstractDetector)]

    printers_: list[object] = [getattr(all_printers, name) for name in dir(all_printers)]
    printers = [p for p in printers_ if isinstance(p, type) and issubclass(p, AbstractPrinter)]

    plugin_detectors, plugin_printers = _plugin_detectors_and_printers()
    detectors += plugin_detectors
    printers += plugin_printers

    return detectors, printers


def choose_detectors(
    args: argparse.Namespace, all_detector_classes: list[type[AbstractDetector]]
) -> list[type[AbstractDetector]]:
    # If detectors are specified, run only these ones

    detectors_to_run = []
    detectors = {d.ARGUMENT: d for d in all_detector_classes}

    if args.detectors_to_run == "all":
        detectors_to_run = [d for d in all_detector_classes if d.DEFAULT]
    else:
        detectors_to_run = __include_detectors(
            set(detectors_to_run), args.detectors_to_run, detectors
        )
        # Results are listed by impact, also for a list of detectors (crytic/slither#2497)
        return sorted(detectors_to_run, key=lambda x: x.IMPACT)

    classification_map = {
        DetectorClassification.HIGH: args.exclude_high,
        DetectorClassification.MEDIUM: args.exclude_medium,
        DetectorClassification.LOW: args.exclude_low,
        DetectorClassification.INFORMATIONAL: args.exclude_informational,
        DetectorClassification.OPTIMIZATION: args.exclude_optimization,
    }
    excluded_classification = [
        classification for classification, included in classification_map.items() if included
    ]
    detectors_to_run = [d for d in detectors_to_run if d.IMPACT not in excluded_classification]

    if args.detectors_to_exclude:
        detectors_to_run = [
            d for d in detectors_to_run if d.ARGUMENT not in args.detectors_to_exclude
        ]

    if args.detectors_to_include:
        detectors_to_run = __include_detectors(
            set(detectors_to_run), args.detectors_to_include, detectors
        )

    detectors_to_run = sorted(detectors_to_run, key=lambda x: x.IMPACT)
    return detectors_to_run


def __include_detectors(
    detectors_to_run: set[type[AbstractDetector]],
    detectors_to_include: str,
    detectors: dict[str, type[AbstractDetector]],
) -> list[type[AbstractDetector]]:
    """The detectors to run and the included ones, in the order of `detectors` (a set of
    classes would order them by object hash, which changes between runs)."""
    include_detectors = detectors_to_include.split(",")

    for detector in include_detectors:
        if detector in detectors:
            detectors_to_run.add(detectors[detector])
        else:
            raise ValueError(f"Error: {detector} is not a detector")

    return [d for d in detectors.values() if d in detectors_to_run]


def choose_printers(
    args: argparse.Namespace, all_printer_classes: list[type[AbstractPrinter]]
) -> list[type[AbstractPrinter]]:
    printers_to_run = []

    # disable default printer
    if args.printers_to_run is None:
        return []

    if args.printers_to_run == "all":
        return all_printer_classes

    printers = {p.ARGUMENT: p for p in all_printer_classes}
    for printer in args.printers_to_run.split(","):
        if printer in printers:
            printers_to_run.append(printers[printer])
        else:
            raise ValueError(f"Error: {printer} is not a printer")
    return printers_to_run


# endregion
###################################################################################
###################################################################################
# region Command line parsing
###################################################################################
###################################################################################


def parse_filter_paths(args: argparse.Namespace, filter_path: bool) -> list[str]:
    paths: object = args.filter_paths if filter_path else args.include_paths
    if paths is None or paths == "":
        return []
    if not isinstance(paths, str):
        option = "filter_paths" if filter_path else "include_paths"
        raise ValueError(f"{option} must be a comma-separated string of paths, not {paths!r}")
    return paths.split(",")


def _add_debug_and_analysis_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the top-level flags: debugging (mostly hidden), analysis options and timing"""
    # debugger command
    parser.add_argument("--debug", help=argparse.SUPPRESS, action="store_true", default=False)

    parser.add_argument("--markdown", help=argparse.SUPPRESS, action=OutputMarkdown, default=False)

    parser.add_argument(
        "--wiki-detectors", help=argparse.SUPPRESS, action=OutputWiki, default=False
    )

    parser.add_argument(
        "--list-detectors-json",
        help=argparse.SUPPRESS,
        action=ListDetectorsJson,
        nargs=0,
        default=False,
    )

    parser.add_argument(
        "--legacy-ast",
        help=argparse.SUPPRESS,
        action="store_true",
        default=defaults_flag_in_config["legacy_ast"],
    )

    parser.add_argument(
        "--context-insensitive-data-dependency",
        help="Use the faster context- and field-insensitive data dependency analysis",
        action="store_true",
        default=defaults_flag_in_config["context_insensitive_data_dependency"],
    )

    parser.add_argument(
        "--reentrancy-untrusted-fixed-callees",
        help="Reentrancy detectors: let state-changing calls to addresses fixed at deployment "
        "(immutable, set in the constructor, or only by owner-guarded setters) call back. By "
        "default only their view calls can't",
        action="store_true",
        default=defaults_flag_in_config["reentrancy_untrusted_fixed_callees"],
    )

    parser.add_argument(
        "--skip-assembly",
        help=argparse.SUPPRESS,
        action="store_true",
        default=defaults_flag_in_config["skip_assembly"],
    )

    parser.add_argument(
        "--perf",
        help=argparse.SUPPRESS,
        action="store_true",
        default=False,
    )

    parser.add_argument(
        "--timing",
        help="Print the time of each pipeline pass, analysis, detector and printer",
        action="store_true",
        default=False,
    )

    parser.add_argument(
        "--verify-ir",
        help="Check the IR after the passes that build it (dominators, SSA); fail on a problem",
        action="store_true",
        default=False,
    )

    # Disable the throw/catch on partial analyses
    parser.add_argument(
        "--disallow-partial", help=argparse.SUPPRESS, action="store_true", default=False
    )


def parse_args(
    detector_classes: list[type[AbstractDetector]],
    printer_classes: list[type[AbstractPrinter]],
) -> argparse.Namespace:
    usage = "slither target [flag]\n"
    usage += "\ntarget can be:\n"
    usage += "\t- file.sol // a Solidity file\n"
    usage += "\t- project_directory // a project directory. See https://github.com/crytic/crytic-compile/#crytic-compile for the supported platforms\n"
    usage += "\t- 0x.. // a contract on mainnet\n"
    usage += f"\t- NETWORK:0x.. // a contract on a different network. Supported networks: {','.join(x for x in SUPPORTED_NETWORK)}\n"

    parser = argparse.ArgumentParser(
        description="For usage information, see https://github.com/crytic/slither/wiki/Usage",
        usage=usage,
    )

    parser.add_argument("filename", help=argparse.SUPPRESS)

    cryticparser.init(parser)

    parser.add_argument(
        "--version",
        help="displays the current version",
        version=metadata.version("slither-analyzer"),
        action="version",
    )

    group_detector = parser.add_argument_group("Detectors")
    group_printer = parser.add_argument_group("Printers")
    group_checklist = parser.add_argument_group(
        "Checklist (consider using https://github.com/crytic/slither-action)"
    )
    group_misc = parser.add_argument_group("Additional options")
    group_filters = parser.add_mutually_exclusive_group()

    group_detector.add_argument(
        "--detect",
        help="Comma-separated list of detectors, defaults to all, "
        f"available detectors: {', '.join(d.ARGUMENT for d in detector_classes)}",
        action="store",
        dest="detectors_to_run",
        default=defaults_flag_in_config["detectors_to_run"],
    )

    group_printer.add_argument(
        "--print",
        help="Comma-separated list of contract information printers, "
        f"available printers: {', '.join(d.ARGUMENT for d in printer_classes)}",
        action="store",
        dest="printers_to_run",
        default=defaults_flag_in_config["printers_to_run"],
    )

    group_printer.add_argument(
        "--printer-filter",
        help="Keep only the table rows of the printers with a cell matching this regex "
        "(for example a contract or function name)",
        action="store",
        dest="printer_filter",
        default=None,
    )

    group_printer.add_argument(
        "--printer-sort",
        help="Sort the table rows of the printers",
        action="store_true",
        dest="printer_sort",
        default=False,
    )

    group_printer.add_argument(
        "--include-interfaces",
        help="Include interfaces from inheritance-graph printer",
        action="store_true",
        dest="include_interfaces",
        default=False,
    )

    group_detector.add_argument(
        "--list-detectors",
        help="List available detectors",
        action=ListDetectors,
        nargs=0,
        default=False,
    )

    group_printer.add_argument(
        "--list-printers",
        help="List available printers",
        action=ListPrinters,
        nargs=0,
        default=False,
    )

    group_detector.add_argument(
        "--exclude",
        help="Comma-separated list of detectors that should be excluded",
        action="store",
        dest="detectors_to_exclude",
        default=defaults_flag_in_config["detectors_to_exclude"],
    )

    group_detector.add_argument(
        "--exclude-dependencies",
        help="Exclude results that are only related to dependencies",
        action="store_true",
        default=defaults_flag_in_config["exclude_dependencies"],
    )

    group_detector.add_argument(
        "--exclude-optimization",
        help="Exclude optimization analyses",
        action="store_true",
        default=defaults_flag_in_config["exclude_optimization"],
    )

    group_detector.add_argument(
        "--exclude-informational",
        help="Exclude informational impact analyses",
        action="store_true",
        default=defaults_flag_in_config["exclude_informational"],
    )

    group_detector.add_argument(
        "--exclude-low",
        help="Exclude low impact analyses",
        action="store_true",
        default=defaults_flag_in_config["exclude_low"],
    )

    group_detector.add_argument(
        "--exclude-medium",
        help="Exclude medium impact analyses",
        action="store_true",
        default=defaults_flag_in_config["exclude_medium"],
    )

    group_detector.add_argument(
        "--exclude-high",
        help="Exclude high impact analyses",
        action="store_true",
        default=defaults_flag_in_config["exclude_high"],
    )

    group_detector.add_argument(
        "--exclude-location",
        help="Exclude file location (filename and lines) from detector messages",
        action="store_true",
        default=defaults_flag_in_config["exclude_location"],
    )

    group_detector.add_argument(
        "--include-detectors",
        help="Comma-separated list of detectors that should be included",
        action="store",
        dest="detectors_to_include",
        default=defaults_flag_in_config["detectors_to_include"],
    )

    fail_on_group = group_detector.add_mutually_exclusive_group()
    fail_on_group.add_argument(
        "--fail-pedantic",
        help="Fail if any findings are detected",
        action="store_const",
        dest="fail_on",
        const=FailOnLevel.PEDANTIC,
    )
    fail_on_group.add_argument(
        "--fail-low",
        help="Fail if any low or greater impact findings are detected",
        action="store_const",
        dest="fail_on",
        const=FailOnLevel.LOW,
    )
    fail_on_group.add_argument(
        "--fail-medium",
        help="Fail if any medium or greater impact findings are detected",
        action="store_const",
        dest="fail_on",
        const=FailOnLevel.MEDIUM,
    )
    fail_on_group.add_argument(
        "--fail-high",
        help="Fail if any high impact findings are detected",
        action="store_const",
        dest="fail_on",
        const=FailOnLevel.HIGH,
    )
    fail_on_group.add_argument(
        "--fail-none",
        "--no-fail-pedantic",
        help="Do not return the number of findings in the exit code",
        action="store_const",
        dest="fail_on",
        const=FailOnLevel.NONE,
    )
    fail_on_group.set_defaults(fail_on=FailOnLevel.PEDANTIC)

    group_detector.add_argument(
        "--show-ignored-findings",
        help="Show all the findings",
        action="store_true",
        default=defaults_flag_in_config["show_ignored_findings"],
    )

    group_detector.add_argument(
        "--warn-unused-ignores",
        help="Warn about slither-disable comments that do not suppress any findings",
        action="store_true",
        default=defaults_flag_in_config["warn_unused_ignores"],
    )

    group_checklist.add_argument(
        "--checklist",
        help="Generate a markdown page with the detector results",
        action="store_true",
        default=False,
    )

    group_checklist.add_argument(
        "--checklist-limit",
        help="Limit the number of results per detector in the markdown file",
        action="store",
        default="",
    )

    group_checklist.add_argument(
        "--markdown-root",
        type=check_and_sanitize_markdown_root,
        help="URL for markdown generation",
        action="store",
        default="",
    )

    group_misc.add_argument(
        "--json",
        help='Export the results as a JSON file ("--json -" to export to stdout)',
        action="store",
        default=defaults_flag_in_config["json"],
    )

    group_misc.add_argument(
        "--sarif",
        help='Export the results as a SARIF JSON file ("--sarif -" to export to stdout)',
        action="store",
        default=defaults_flag_in_config["sarif"],
    )

    group_misc.add_argument(
        "--sarif-input",
        help="Sarif input (beta)",
        action="store",
        default=defaults_flag_in_config["sarif_input"],
    )

    group_misc.add_argument(
        "--sarif-triage",
        help="Sarif triage (beta)",
        action="store",
        default=defaults_flag_in_config["sarif_triage"],
    )

    group_misc.add_argument(
        "--json-types",
        help="Comma-separated list of result types to output to JSON, defaults to "
        + f"{','.join(output_type for output_type in DEFAULT_JSON_OUTPUT_TYPES)}. "
        + f"Available types: {','.join(output_type for output_type in JSON_OUTPUT_TYPES)}",
        action="store",
        default=defaults_flag_in_config["json-types"],
    )

    group_misc.add_argument(
        "--zip",
        help="Export the results as a zipped JSON file",
        action="store",
        default=defaults_flag_in_config["zip"],
    )

    group_misc.add_argument(
        "--zip-type",
        help=f"Zip compression type. One of {','.join(ZIP_TYPES_ACCEPTED.keys())}. Default lzma",
        action="store",
        default=defaults_flag_in_config["zip_type"],
    )

    group_misc.add_argument(
        "--disable-color",
        help="Disable output colorization",
        action="store_true",
        default=defaults_flag_in_config["disable_color"],
    )

    group_misc.add_argument(
        "--triage-mode",
        help="Run triage mode (save results in triage database)",
        action="store_true",
        dest="triage_mode",
        default=False,
    )

    group_misc.add_argument(
        "--triage-database",
        help="File path to the triage database (default: slither.db.json)",
        action="store",
        dest="triage_database",
        default=defaults_flag_in_config["triage_database"],
    )

    group_misc.add_argument(
        "--config-file",
        help="Provide a config file (default: slither.config.json or slither.conf.json)",
        action="store",
        dest="config_file",
        default=None,
    )

    group_misc.add_argument(
        "--change-line-prefix",
        help="Change the line prefix (default #) for the displayed source codes (i.e. file.sol#1).",
        action="store",
        dest="change_line_prefix",
        default="#",
    )

    group_misc.add_argument(
        "--vyper",
        help="The Vyper compiler to use (default: vyper on PATH); vyper= in the Python API",
        action="store",
        default=None,
    )

    group_misc.add_argument(
        "--generate-patches",
        help="Generate patches (json output only)",
        action="store_true",
        default=False,
    )

    group_misc.add_argument(
        "--no-fail",
        help="Do not fail in case of parsing (echidna mode only)",
        action="store_true",
        default=defaults_flag_in_config["no_fail"],
    )

    group_filters.add_argument(
        "--filter-paths",
        help="Regex filter to exclude detector results matching file path e.g. (mocks/|test/)",
        action="store",
        dest="filter_paths",
        default=defaults_flag_in_config["filter_paths"],
    )

    group_filters.add_argument(
        "--diff",
        help="Keep only the results with an element on a line changed since a git revision "
        "(git diff REF in the current directory) e.g. origin/main",
        action="store",
        metavar="REF",
        dest="diff",
        default=defaults_flag_in_config["diff"],
    )

    group_filters.add_argument(
        "--include-paths",
        help="Regex filter to include detector results matching file path e.g. (src/|contracts/). Opposite of --filter-paths",
        action="store",
        dest="include_paths",
        default=defaults_flag_in_config["include_paths"],
    )

    _add_debug_and_analysis_arguments(parser)

    if len(sys.argv) == 1:
        parser.print_help(sys.stderr)
        sys.exit(1)

    args = parser.parse_args()
    read_config_file(args)

    args.filter_paths = parse_filter_paths(args, True)
    args.include_paths = parse_filter_paths(args, False)

    # Verify our json-type output is valid
    args.json_types = set(args.json_types.split(","))
    for json_type in args.json_types:
        if json_type not in JSON_OUTPUT_TYPES:
            raise ValueError(f'Error: "{json_type}" is not a valid JSON result output type.')

    return args


class ListDetectors(argparse.Action):
    def __call__(self, parser: Any, *args: Any, **kwargs: Any) -> None:
        detectors, _ = get_detectors_and_printers()
        output_detectors(detectors)
        parser.exit()


class ListDetectorsJson(argparse.Action):
    def __call__(self, parser: Any, *args: Any, **kwargs: Any) -> None:
        detectors, _ = get_detectors_and_printers()
        detector_types_json = output_detectors_json(detectors)
        print(json.dumps(detector_types_json))
        parser.exit()


class ListPrinters(argparse.Action):
    def __call__(self, parser: Any, *args: Any, **kwargs: Any) -> None:
        _, printers = get_detectors_and_printers()
        output_printers(printers)
        parser.exit()


class OutputMarkdown(argparse.Action):
    def __call__(
        self,
        parser: Any,
        namespace: Any,
        values: str | Sequence[Any] | None,
        option_string: Any = None,
    ) -> None:
        detectors, printers = get_detectors_and_printers()
        assert isinstance(values, str)
        output_to_markdown(detectors, printers, values)
        parser.exit()


class OutputWiki(argparse.Action):
    def __call__(
        self,
        parser: Any,
        namespace: Any,
        values: str | Sequence[Any] | None,
        option_string: Any = None,
    ) -> None:
        detectors, _ = get_detectors_and_printers()
        assert isinstance(values, str)
        output_wiki(detectors, values)
        parser.exit()


# endregion
###################################################################################
###################################################################################
# region CustomFormatter
###################################################################################
###################################################################################


class FormatterCryticCompile(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # for i, msg in enumerate(record.msg):
        record_args = record.args
        if (
            record.msg.startswith("Compilation warnings/errors on ")
            and isinstance(record_args, tuple)
            and len(record_args) > 1
            and isinstance(record_args[1], str)
        ):
            lines = [red(x) if "Error" in x else x for x in record_args[1].split("\n")]
            record.args = (record_args[0], "\n".join(lines))
        return super().format(record)


# endregion
###################################################################################
###################################################################################
# region Main
###################################################################################
###################################################################################


def _compilation_error_message(error: str, args: argparse.Namespace) -> str:
    """The error of a failed compilation, without the solc diagnostics printed before it"""
    if not error.startswith("Invalid solc compilation"):
        return f"Compilation failed: {error}\n(--debug shows the traceback)"
    if not args.solc_disable_warnings:
        error = "solc reported the errors above"
    return (
        f"Compilation failed: {error}\n"
        "Fix the errors, or select a compatible compiler with --solc or solc-select "
        "(--debug shows the traceback)"
    )


def main() -> None:
    # Codebase with complex domninators can lead to a lot of SSA recursive call
    sys.setrecursionlimit(1500)

    detectors, printers = get_detectors_and_printers()

    gc.callbacks.append(_freeze_survivors)
    try:
        main_impl(all_detector_classes=detectors, all_printer_classes=printers)
    except SystemExit as exit_request:
        _exit_without_teardown(exit_request.code)


def _freeze_survivors(phase: str, info: dict[str, int]) -> None:
    """After a full collection, exclude the objects that survived it from later ones.

    The analysis keeps most of what it builds until the end, and each full collection
    traversed the whole heap: about a third of the run time on large codebases. Later
    full collections then traverse only what was allocated since. A survivor that becomes
    garbage later is still freed when its last reference goes; only a cycle of them is
    not, until the process exits (the command line exits after its analysis)."""
    if phase == "stop" and info["generation"] == 2:
        gc.freeze()


def _exit_without_teardown(code: object) -> NoReturn:
    """Exit with the status sys.exit(code) gives, without freeing the analysis.

    Freeing the objects of a large codebase at interpreter exit takes tens of seconds; the
    command line leaves it to the operating system once its output is flushed (the files it
    wrote are closed when written)."""
    if code is None:
        status = 0
    elif isinstance(code, int):
        status = code
    else:
        print(code, file=sys.stderr)
        status = 1
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)


def _add_json_results(
    json_results: dict[str, Any],
    args: argparse.Namespace,
    slither_instances: list[Slither],
    results_detectors: list[dict[str, Any]],
    results_printers: list[JsonDict],
) -> None:
    """Add the results of the --json-types selected by the user to the JSON output"""
    # Add our compilation information to JSON (SlithIR text is loaded without compilation)
    if "compilations" in args.json_types:
        json_results["compilations"] = [
            generate_standard_export(slither_instance.crytic_compile)
            for slither_instance in slither_instances
            if slither_instance.crytic_compile is not None
        ]

    # Add our detector results to JSON if desired.
    if results_detectors and "detectors" in args.json_types:
        json_results["detectors"] = results_detectors

    # Add our printer results to JSON if desired.
    if results_printers and "printers" in args.json_types:
        json_results["printers"] = results_printers

    _add_json_listings(json_results, args)


def _add_json_listings(json_results: dict[str, Any], args: argparse.Namespace) -> None:
    """Add the lists of detectors and printers and the timing data, if selected"""
    # Add our detector types to JSON
    if "list-detectors" in args.json_types:
        detectors, _ = get_detectors_and_printers()
        json_results["list-detectors"] = output_detectors_json(detectors)

    # Add our detector types to JSON
    if "list-printers" in args.json_types:
        _, printers = get_detectors_and_printers()
        json_results["list-printers"] = output_printers_json(printers)

    # Add timing data to JSON if requested
    if "timing" in args.json_types and args.timing:
        from slither.utils.timing import PhaseTimer

        json_results["timing"] = PhaseTimer.get().report()


def _fail_on_detection(fail_on: FailOnLevel, results_detectors: list[dict[str, Any]]) -> bool:
    """Whether the detector results reach the --fail-on level"""
    if fail_on is FailOnLevel.HIGH:
        return any(result["impact"] == "High" for result in results_detectors)
    if fail_on is FailOnLevel.MEDIUM:
        return any(result["impact"] in ["Medium", "High"] for result in results_detectors)
    if fail_on is FailOnLevel.LOW:
        return any(result["impact"] in ["Low", "Medium", "High"] for result in results_detectors)
    if fail_on is FailOnLevel.PEDANTIC:
        return bool(results_detectors)
    return False


def needs_bytecode(args: argparse.Namespace, printer_classes: list[type[AbstractPrinter]]) -> bool:
    """Whether the run reads bytecode: a printer that needs it, or compilations in the JSON.

    Otherwise a Foundry project is compiled for its ASTs only, which is several times faster.
    """
    if any(printer.NEEDS_BYTECODE for printer in printer_classes):
        return True
    return "compilations" in args.json_types


def main_impl(
    all_detector_classes: list[type[AbstractDetector]],
    all_printer_classes: list[type[AbstractPrinter]],
) -> None:
    """
    :param all_detector_classes: A list of all detectors that can be included/excluded.
    :param all_printer_classes: A list of all printers that can be included.
    """
    # Set logger of Slither to info, to catch warnings related to the arg parsing
    logger.setLevel(logging.INFO)
    args = parse_args(all_detector_classes, all_printer_classes)

    cp: cProfile.Profile | None = None
    if args.perf:
        cp = cProfile.Profile()
        cp.enable()

    # Enable phase timing if requested
    if args.timing:
        from slither.utils.timing import PhaseTimer

        timer = PhaseTimer.get()
        timer.reset()  # Clear accumulated data from previous runs
        timer.enabled = True

    # Set colorization option
    set_colorization_enabled(False if args.disable_color else sys.stdout.isatty())

    # Set whether to exclude location info from detector messages
    set_exclude_location(args.exclude_location)

    # Define some variables for potential JSON output
    json_results: dict[str, Any] = {}
    output_error = None
    outputting_json = args.json is not None
    outputting_json_stdout = args.json == "-"
    outputting_sarif = args.sarif is not None
    outputting_sarif_stdout = args.sarif == "-"
    outputting_zip = args.zip is not None
    if args.zip_type not in ZIP_TYPES_ACCEPTED:
        to_log = f"Zip type not accepted, it must be one of {','.join(ZIP_TYPES_ACCEPTED.keys())}"
        logger.error(to_log)

    # If we are outputting JSON, capture all standard output. If we are outputting to stdout, we block typical stdout
    # output.
    if outputting_json or outputting_sarif:
        StandardOutputCapture.enable(outputting_json_stdout or outputting_sarif_stdout)

    printer_classes = choose_printers(args, all_printer_classes)
    detector_classes = choose_detectors(args, all_detector_classes)
    if not needs_bytecode(args, printer_classes):
        args.foundry_ast_only = True

    default_log = logging.INFO if not args.debug else logging.DEBUG

    for l_name, l_level in [
        ("Slither", default_log),
        ("Contract", default_log),
        ("Function", default_log),
        ("Node", default_log),
        ("Parsing", default_log),
        ("Detectors", default_log),
        ("FunctionSolc", default_log),
        ("ExpressionParsing", default_log),
        ("TypeParsing", default_log),
        ("SSA_Conversion", default_log),
        ("Printers", default_log),
    ]:
        logger_level = logging.getLogger(l_name)
        logger_level.setLevel(l_level)

    # Output to stdout for better Unix CLI compatibility, but use stderr when
    # JSON/SARIF is being output to stdout to avoid mixing logs with structured output
    if outputting_json_stdout or outputting_sarif_stdout:
        console_handler = logging.StreamHandler(sys.stderr)
    else:
        console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)

    console_handler.setFormatter(FormatterCryticCompile())

    crytic_compile_error = logging.getLogger("CryticCompile")
    crytic_compile_error.addHandler(console_handler)
    crytic_compile_error.propagate = False
    crytic_compile_error.setLevel(logging.INFO)

    results_detectors: list[dict[str, Any]] = []
    results_printers: list[JsonDict] = []
    try:
        filename = args.filename

        # SlithIR text is loaded without compilation
        if filename.endswith(SLITHIR_EXTENSION):
            (
                slither_instance,
                results_detectors,
                results_printers,
                number_contracts,
            ) = process_single(filename, args, detector_classes, printer_classes)
            slither_instances = [slither_instance]

        # Rely on CryticCompile to discern the underlying type of compilations.
        else:
            (
                slither_instances,
                results_detectors,
                results_printers,
                number_contracts,
            ) = process_all(filename, args, detector_classes, printer_classes)

        # Determine if we are outputting JSON
        if outputting_json or outputting_zip or outputting_sarif:
            _add_json_results(
                json_results, args, slither_instances, results_detectors, results_printers
            )

        # Output our results to markdown if we wish to compile a checklist.
        if args.checklist:
            output_results_to_markdown(
                results_detectors, args.checklist_limit, args.show_ignored_findings
            )

        # Don't print the number of result for printers
        if number_contracts == 0:
            logger.warning(red("No contract was analyzed"))
        if printer_classes:
            logger.info("%s analyzed (%d contracts)", filename, number_contracts)
        else:
            logger.info(
                "%s analyzed (%d contracts with %d detectors), %d result(s) found",
                filename,
                number_contracts,
                len(detector_classes),
                len(results_detectors),
            )

    except InvalidCompilation as compilation_error:
        output_error = str(compilation_error)
        if args.debug:
            traceback.print_exc()
        logger.error(red(_compilation_error_message(output_error, args)))

    except SlitherException as slither_exception:
        output_error = str(slither_exception)
        traceback.print_exc()
        logging.error(red("Error:"))
        logging.error(red(output_error))
        logging.error("Please report an issue to https://github.com/crytic/slither/issues")

    # If we are outputting JSON, capture the redirected output and disable the redirect to output the final JSON.
    if outputting_json:
        if "console" in args.json_types:
            json_results["console"] = {
                "stdout": StandardOutputCapture.get_stdout_output(),
                "stderr": StandardOutputCapture.get_stderr_output(),
            }
        StandardOutputCapture.disable()
        output_to_json(None if outputting_json_stdout else args.json, output_error, json_results)

    if outputting_sarif:
        StandardOutputCapture.disable()
        output_to_sarif(
            None if outputting_sarif_stdout else args.sarif,
            json_results,
            detector_classes,
        )

    if outputting_zip:
        output_to_zip(args.zip, output_error, json_results, args.zip_type)

    if args.perf and cp:
        cp.disable()
        stats = pstats.Stats(cp).sort_stats("cumtime")
        stats.print_stats()

    if args.timing:
        from slither.utils.timing import PhaseTimer

        # Skip text output when JSON goes to stdout to avoid corruption
        if not outputting_json_stdout:
            print("\n" + PhaseTimer.get().report_text())

    fail_on_detection = _fail_on_detection(FailOnLevel(args.fail_on), results_detectors)

    # Exit with them appropriate status code
    if (output_error is not None and output_error != "") or fail_on_detection:
        sys.exit(-1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()

# endregion
