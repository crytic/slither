"""Drive differential runs over generated programs or existing Solidity files."""

import random
import tempfile
from dataclasses import asdict
from pathlib import Path

from slither import Slither
from slither.core.declarations.contract import Contract
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions, ProgramGenerator
from slither.slithir.interpreter.difffuzz.harness import ProgramReport, run_contract
from slither.slithir.interpreter.difffuzz.vyper_generator import VyperProgramGenerator


def solc_path(version: str) -> str:
    from solc_select import solc_select

    path = solc_select.artifact_path(version)
    if not path.exists():
        solc_select.install_artifacts([version])
    return path.as_posix()


def parse_version(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(part) for part in version.split("."))
    return major, minor, patch


def _deployable(contract: Contract, path: Path) -> bool:
    if contract.compilation_unit.is_vyper:
        # Modules are compiled into the contract of the file
        return contract.name == path.stem
    return not (contract.is_interface or contract.is_library or contract.is_abstract)


AUTO_VERSIONS = ("0.8.28", "0.8.19", "0.7.6", "0.6.12", "0.5.17", "0.4.26")


def compile_file(path: Path, version: str, via_ir: bool = False) -> Slither | str:
    """Slither for `path` compiled with `version` ("auto": the newest that compiles), or an error.

    With `via_ir`, solc generates code through Yul, which evaluates the operands of binary
    operators left to right like SlithIR (the legacy code generator evaluates them right to left).
    """
    if path.suffix == ".vy":
        try:
            return Slither(path.as_posix())
        except Exception as failure:  # the program does not compile
            return str(failure).strip().splitlines()[-1] if str(failure).strip() else repr(failure)
    error = ""
    for candidate in AUTO_VERSIONS if version == "auto" else (version,):
        try:
            solc_args = "--via-ir" if via_ir and parse_version(candidate) >= (0, 8, 13) else ""
            return Slither(path.as_posix(), solc=solc_path(candidate), solc_args=solc_args)
        except Exception as failure:  # the input program does not compile with this version
            error = str(failure).strip().splitlines()[-1] if str(failure).strip() else repr(failure)
    return error


def run_file(
    path: Path,
    version: str,
    seed: int,
    transactions: int,
    *,
    trace: bool = False,
    via_ir: bool = False,
    ssa: bool = False,
) -> list[ProgramReport]:
    """Differentially test every deployable contract of a Solidity file (`ssa`: both IR forms)."""
    slither = compile_file(path, version, via_ir)
    if isinstance(slither, str):
        return [ProgramReport(path.name, "compile-error", reason=slither)]
    reports: list[ProgramReport] = []
    for contract in slither.contracts_derived:
        if _deployable(contract, path):
            rng = random.Random(f"{seed}:{contract.name}")
            reports.append(run_contract(contract, rng, transactions, trace, ssa))
    return reports


def generated_program(seed: int, version: str, options: GeneratorOptions | None = None) -> str:
    return ProgramGenerator(seed, parse_version(version), options).program()


def run_generated(
    seed: int,
    version: str,
    transactions: int,
    *,
    options: GeneratorOptions | None = None,
    keep: Path | None = None,
    trace: bool = False,
    via_ir: bool = False,
    ssa: bool = False,
) -> tuple[ProgramReport, str]:
    """Generate the program for `seed`, then compare the EVM and the interpreter on it."""
    source = generated_program(seed, version, options)
    directory = keep or Path(tempfile.mkdtemp(prefix="slithir-fuzz-"))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"fuzz_{seed}.sol"
    path.write_text(source)
    reports = run_file(path, version, seed, transactions, trace=trace, via_ir=via_ir, ssa=ssa)
    reports = [r for r in reports if r.contract != "FuzzBase"]
    report = reports[0] if reports else ProgramReport("Fuzz", "skipped", reason="no contract")
    if keep is None:
        path.unlink()
        directory.rmdir()
    return report, source


def run_generated_vyper(
    seed: int,
    transactions: int,
    *,
    keep: Path | None = None,
    trace: bool = False,
    ssa: bool = False,
) -> tuple[ProgramReport, str]:
    """Generate the Vyper program for `seed`, then compare the EVM and the interpreter on it."""
    source = VyperProgramGenerator(seed).program()
    directory = keep or Path(tempfile.mkdtemp(prefix="slithir-vyper-fuzz-"))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"fuzz_{seed}.vy"
    path.write_text(source)
    reports = run_file(path, "vyper", seed, transactions, trace=trace, ssa=ssa)
    report = reports[0] if reports else ProgramReport(path.stem, "skipped", reason="no contract")
    if keep is None:
        path.unlink()
        directory.rmdir()
    return report, source


def report_json(report: ProgramReport) -> dict[str, object]:
    data: dict[str, object] = dict(asdict(report))
    return data
