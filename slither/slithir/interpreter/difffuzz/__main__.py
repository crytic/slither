"""Command line: python -m slither.slithir.interpreter.difffuzz
{generate,vyper,files,semantic,corpus} ..."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from slither.slithir.interpreter.difffuzz.corpora import (
    CORPORA,
    CaseResult,
    RunOptions,
    cache_directory,
    result_json,
    run_corpus,
    run_semantic_case,
)
from slither.slithir.interpreter.difffuzz.fuzz import (
    report_json,
    run_file,
    run_generated,
    run_generated_vyper,
)
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.interpreter.difffuzz.harness import ProgramReport


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Differentially test the SlithIR interpreter against solc bytecode in revm."
    )
    sub = parser.add_subparsers(dest="mode", required=True)
    generate = sub.add_parser("generate", help="fuzz with generated programs")
    generate.add_argument("--seed", type=int, default=0, help="first seed")
    generate.add_argument("--count", type=int, default=20, help="number of programs")
    generate.add_argument("--keep", type=Path, help="directory where programs are kept")
    generate.add_argument(
        "--short-circuit-side-effects",
        action="store_true",
        help="allow calls with side effects on the right of && and ||",
    )
    vyper = sub.add_parser("vyper", help="fuzz with generated Vyper programs")
    vyper.add_argument("--seed", type=int, default=0, help="first seed")
    vyper.add_argument("--count", type=int, default=20, help="number of programs")
    vyper.add_argument("--keep", type=Path, help="directory where programs are kept")
    files = sub.add_parser("files", help="test the deployable contracts of Solidity or Vyper files")
    files.add_argument("paths", nargs="+", type=Path)
    _add_corpus_parsers(sub)
    for sub_parser in (generate, files):
        sub_parser.add_argument(
            "--solc", default="0.8.28", help="solc version (files: 'auto' tries several)"
        )
        sub_parser.add_argument(
            "--via-ir",
            action="store_true",
            help="compile through Yul (solc >= 0.8.13) instead of the legacy code generator",
        )
    for sub_parser in (generate, files, vyper):
        sub_parser.add_argument("--txs", type=int, default=20, help="transactions per contract")
        sub_parser.add_argument("--json", action="store_true", help="print JSON lines")
        sub_parser.add_argument(
            "--trace",
            action="store_true",
            help="trace the EVM to also compare every slot it wrote (slow)",
        )
        sub_parser.add_argument(
            "--ssa",
            action="store_true",
            help="also interpret the SSA form (node.irs_ssa), which must agree with the EVM too",
        )
    return parser


def _add_corpus_parsers(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    semantic = sub.add_parser(
        "semantic", help="replay solc semantic tests (isoltest files) against their expectations"
    )
    semantic.add_argument("paths", nargs="+", type=Path)
    corpus = sub.add_parser(
        "corpus", help="fetch an external corpus at its pinned commit and run it"
    )
    corpus.add_argument("name", choices=sorted(CORPORA))
    corpus.add_argument(
        "--cache", type=Path, help="checkout directory (default: $SLITHIR_CORPORA_DIR)"
    )
    corpus.add_argument("--jobs", type=int, default=2, help="cases run at once")
    corpus.add_argument("--timeout", type=float, default=300, help="seconds per case")
    corpus.add_argument("--limit", type=int, help="run at most this many cases")
    corpus.add_argument("--match", default="", help="only the cases whose name contains this")
    corpus.add_argument("--vyper-bin", default="", help="directory of the vyper executable")
    for sub_parser in (semantic, corpus):
        sub_parser.add_argument(
            "--txs", type=int, default=20, help="random transactions per contract (0: none)"
        )
        sub_parser.add_argument("--json", action="store_true", help="print JSON lines")
        sub_parser.add_argument(
            "--no-ssa", action="store_true", help="do not interpret the SSA form too"
        )
        sub_parser.add_argument(
            "--pipeline",
            choices=sorted(_PIPELINES),
            default="default",
            help="solc pipeline of semantic tests: the test's own (via-IR unless legacy only), "
            "via-ir, legacy or both",
        )


_PIPELINES: dict[str, tuple[bool | None, ...]] = {
    "default": (None,),
    "via-ir": (True,),
    "legacy": (False,),
    "both": (True, False),
}


def _print_case(result: CaseResult, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result_json(result)))
        return
    fuzz = f" [fuzz: {result.fuzz} {result.fuzz_reason}]" if result.fuzz else ""
    print(f"{result.corpus} {result.case}: {result.status} {result.reason}{fuzz}")


def _run_corpora(args: argparse.Namespace) -> int:
    statuses: Counter[str] = Counter()
    fuzz: Counter[str] = Counter()
    if args.mode == "semantic":
        results = (
            run_semantic_case(
                "semantic", path, path.parent, not args.no_ssa, args.txs, via_ir=via_ir
            )
            for path in args.paths
            for via_ir in _PIPELINES[args.pipeline]
        )
    else:
        options = RunOptions(
            not args.no_ssa,
            args.txs,
            args.jobs,
            args.limit,
            args.match,
            args.vyper_bin,
            args.timeout,
            _PIPELINES[args.pipeline],
        )
        results = run_corpus(args.name, args.cache or cache_directory(), options)
    for result in results:
        statuses[result.status] += 1
        if result.fuzz:
            fuzz[result.fuzz] += 1
        _print_case(result, args.json)
    print(json.dumps({"summary": dict(statuses), "fuzz": dict(fuzz)}), file=sys.stderr)
    return 1 if statuses["divergence"] + statuses["crash"] + fuzz["divergence"] else 0


def _print(report: ProgramReport, label: str, as_json: bool) -> None:
    if as_json:
        data = report_json(report)
        data["label"] = label
        print(json.dumps(data))
        return
    print(f"{label} {report.contract}: {report.status} {report.reason}")
    for mismatch in report.mismatches:
        print(f"    {mismatch}")


def main() -> int:
    args = _parser().parse_args()
    if args.mode in ("semantic", "corpus"):
        return _run_corpora(args)
    statuses: Counter[str] = Counter()
    if args.mode == "vyper":
        for seed in range(args.seed, args.seed + args.count):
            report, _ = run_generated_vyper(
                seed, args.txs, keep=args.keep, trace=args.trace, ssa=args.ssa
            )
            statuses[report.status] += 1
            _print(report, f"seed {seed}", args.json)
    elif args.mode == "generate":
        options = GeneratorOptions(
            side_effects_in_short_circuit=args.short_circuit_side_effects, ssa_stress=args.ssa
        )
        for seed in range(args.seed, args.seed + args.count):
            report, _ = run_generated(
                seed,
                args.solc,
                args.txs,
                options=options,
                keep=args.keep,
                trace=args.trace,
                via_ir=args.via_ir,
                ssa=args.ssa,
            )
            statuses[report.status] += 1
            _print(report, f"seed {seed}", args.json)
    else:
        for path in args.paths:
            for report in run_file(
                path, args.solc, 0, args.txs, trace=args.trace, via_ir=args.via_ir, ssa=args.ssa
            ):
                statuses[report.status] += 1
                _print(report, str(path), args.json)
    print(json.dumps({"summary": dict(statuses)}), file=sys.stderr)
    failures = statuses["mismatch"] + statuses["interpreter-error"] + statuses["crash"]
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
