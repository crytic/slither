"""Command line: python -m slither.slithir.interpreter.difffuzz
{generate,vyper,files,semantic,corpus,oracle,structure} ..."""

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
    solc_path,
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
    _add_oracle_parser(sub)
    _add_structure_parser(sub)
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


def _add_oracle_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    from slither.slithir.interpreter.difffuzz.oracle_campaign import ORACLES

    oracle = sub.add_parser(
        "oracle", help="check an analysis against the interpreter (soundness and precision)"
    )
    oracle.add_argument("analysis", choices=sorted(ORACLES))
    source = oracle.add_mutually_exclusive_group(required=True)
    source.add_argument("--generate", type=int, metavar="N", help="N generated programs")
    source.add_argument("--corpus", choices=sorted(CORPORA), help="an external corpus")
    source.add_argument("--files", type=Path, nargs="+", help="Solidity or Vyper files")
    oracle.add_argument("--seed", type=int, default=0, help="first generated seed")
    oracle.add_argument(
        "--solc", default="0.8.28", help="solc version of generated programs, or 'vyper'"
    )
    oracle.add_argument("--via-ir", action="store_true", help="compile generated programs via-IR")
    oracle.add_argument("--cache", type=Path, help="corpus checkout directory")
    oracle.add_argument("--limit", type=int, help="run at most this many corpus cases")
    oracle.add_argument("--match", default="", help="only the cases whose name contains this")
    oracle.add_argument("--vyper-bin", default="", help="directory of the vyper executable")
    oracle.add_argument("--jobs", type=int, default=2, help="cases run at once")
    oracle.add_argument("--timeout", type=float, default=300, help="seconds per case")
    oracle.add_argument("--txs", type=int, default=20, help="random transactions per contract")
    oracle.add_argument("--json", action="store_true", help="print JSON lines")
    oracle.add_argument(
        "--pipeline", choices=sorted(_PIPELINES), default="default", help="see `semantic`"
    )


def _add_structure_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    structure = sub.add_parser(
        "structure",
        help="verify the SSA, the dominators and the IR text round trip of every function",
    )
    source = structure.add_mutually_exclusive_group(required=True)
    source.add_argument("--targets", nargs="+", help="crytic-compile targets (built projects)")
    source.add_argument("--corpus", choices=sorted(CORPORA), help="a semantic test corpus")
    structure.add_argument(
        "--ignore-compile", action="store_true", help="use the project's existing build"
    )
    structure.add_argument("--cache", type=Path, help="corpus checkout directory")
    structure.add_argument("--jobs", type=int, default=2, help="corpus cases run at once")
    structure.add_argument("--timeout", type=float, default=300, help="seconds per case")
    structure.add_argument(
        "--pipeline", choices=sorted(_PIPELINES), default="default", help="see `semantic`"
    )


def _run_structure(args: argparse.Namespace) -> int:
    from slither import Slither
    from slither.slithir.interpreter.difffuzz import oracle_campaign as oc
    from slither.slithir.utils.structure_check import check_slither

    failures = 0
    if args.corpus is not None:
        from slither.slithir.interpreter.difffuzz.semantic import SOLC_VERSION

        solc_path(SOLC_VERSION)
        cases = oc.corpus_cases(
            args.corpus, args.cache or cache_directory(), _PIPELINES[args.pipeline]
        )
        statuses: Counter[str] = Counter()
        functions = 0
        for result in oc.campaign(oc.run_structure_case, cases, args.jobs, args.timeout):
            statuses[result.status] += 1
            functions += result.checked
            if result.status != oc.OK:
                print(json.dumps(result.to_json()), flush=True)
        print(json.dumps({"summary": dict(statuses), "functions": functions}), file=sys.stderr)
        return 1 if statuses[oc.VIOLATION] + statuses[oc.CRASH] else 0
    for target in args.targets:
        report = check_slither(Slither(target, ignore_compile=args.ignore_compile))
        counts = {check: len(found) for check, found in report.problems.items()}
        summary = {"target": target, "functions": report.functions, "problems": counts}
        print(json.dumps({**summary, "details": report.problems}), flush=True)
        print(json.dumps(summary), file=sys.stderr)
        failures += sum(counts.values())
    return 1 if failures else 0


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


def _run_oracle(args: argparse.Namespace) -> int:
    import functools
    import os

    from slither.slithir.interpreter.difffuzz import oracle_campaign as oc

    cases: list[oc.Case]
    if args.generate is not None:
        seeds = range(args.seed, args.seed + args.generate)
        cases = [oc.GeneratedCase(seed, args.solc, args.via_ir) for seed in seeds]
    elif args.files:
        version = "vyper" if args.files[0].suffix == ".vy" else args.solc
        cases = [oc.FileCase(path, version, args.via_ir) for path in args.files]
    else:
        if args.vyper_bin:
            os.environ["PATH"] = f"{args.vyper_bin}{os.pathsep}{os.environ.get('PATH', '')}"
        cache = args.cache or cache_directory()
        cases = oc.corpus_cases(args.corpus, cache, _PIPELINES[args.pipeline])
        cases = [case for case in cases if args.match in case.name][: args.limit]
    # The compiler is installed once, before the cases run in parallel
    if args.corpus is not None and CORPORA[args.corpus].kind == "semantic":
        from slither.slithir.interpreter.difffuzz.semantic import SOLC_VERSION

        solc_path(SOLC_VERSION)
    elif args.corpus is None and args.solc not in ("vyper", "auto"):
        solc_path(args.solc)
    run = functools.partial(oc.run_case, args.analysis, transactions=args.txs)
    statuses: Counter[str] = Counter()
    metrics: Counter[str] = Counter()
    checked = 0
    for result in oc.campaign(run, cases, args.jobs, args.timeout):
        statuses[result.status] += 1
        metrics.update(result.metrics)
        checked += result.checked
        if args.json:
            print(json.dumps(result.to_json()), flush=True)
        elif result.status != oc.OK:
            print(f"{result.case}: {result.status} {result.reason}", flush=True)
            for violation in result.violations[:5]:
                print(f"    {violation}", flush=True)
    summary = {"summary": dict(statuses), "checked": checked, "metrics": dict(metrics)}
    print(json.dumps(summary), file=sys.stderr)
    return 1 if statuses[oc.VIOLATION] + statuses[oc.CRASH] else 0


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
    if args.mode == "oracle":
        return _run_oracle(args)
    if args.mode == "structure":
        return _run_structure(args)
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
