"""Drive differential runs over generated programs or existing Solidity files."""

import random
import re
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from crytic_compile import CryticCompile, InvalidCompilation

from slither import Slither
from slither.core.declarations.contract import Contract
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions, ProgramGenerator
from slither.slithir.interpreter.difffuzz.harness import ProgramReport, run_contract
from slither.slithir.interpreter.difffuzz.vyper_generator import VyperProgramGenerator
from slither.vyper_parsing.compilation import vyper_platform_for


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

# The line of a compiler's output that names the error, such as "TypeError: ..."
_ERROR_LINE = re.compile(r"^(?:\w*Error|vyper\.exceptions\.\w+):.*$", re.MULTILINE)


def _compile_error(failure: InvalidCompilation) -> str:
    message = str(failure).strip()
    match = _ERROR_LINE.search(message)
    return match.group(0) if match else message or repr(failure)


def _compile(path: Path, version: str, via_ir: bool) -> CryticCompile | str:
    target = path.as_posix()
    if path.suffix == ".vy":
        try:
            return CryticCompile(vyper_platform_for(target, {}) or target)
        except InvalidCompilation as failure:
            return _compile_error(failure)
    error = ""
    for candidate in AUTO_VERSIONS if version == "auto" else (version,):
        solc_args = "--via-ir" if via_ir and parse_version(candidate) >= (0, 8, 13) else ""
        try:
            return CryticCompile(target, solc=solc_path(candidate), solc_args=solc_args)
        except InvalidCompilation as failure:
            error = _compile_error(failure)
    return error


def compile_file(path: Path, version: str, via_ir: bool = False) -> Slither | str:
    """Slither for `path` compiled with `version` ("auto": the newest that compiles), or the
    compiler's error. A failure of Slither itself is raised.

    With `via_ir`, solc generates code through Yul (from 0.8.13; older versions use the legacy
    code generator). SlithIR follows the pipeline of the compilation unit.
    """
    compilation = _compile(path, version, via_ir)
    return compilation if isinstance(compilation, str) else Slither(compilation)


def run_file(
    path: Path,
    version: str,
    seed: int,
    transactions: int,
    *,
    trace: bool = False,
    via_ir: bool = False,
    ssa: bool = False,
    every: bool = False,
) -> list[ProgramReport]:
    """Differentially test every deployable contract of a Solidity file (`ssa`: both IR forms;
    `every`: call each public function once before the random transactions)."""
    try:
        slither = compile_file(path, version, via_ir)
    except Exception as error:  # a crash of Slither fails the run, like a crash in a contract
        return [ProgramReport(path.name, "crash", reason=f"{type(error).__name__}: {error}")]
    if isinstance(slither, str):
        return [ProgramReport(path.name, "compile-error", reason=slither)]
    reports: list[ProgramReport] = []
    for contract in slither.contracts_derived:
        if _deployable(contract, path):
            rng = random.Random(f"{seed}:{contract.name}")
            reports.append(run_contract(contract, rng, transactions, trace, ssa, every=every))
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
    with _program_file(source, f"fuzz_{seed}.sol", keep) as path:
        reports = run_file(path, version, seed, transactions, trace=trace, via_ir=via_ir, ssa=ssa)
    reports = [r for r in reports if r.contract != "FuzzBase"]
    report = reports[0] if reports else ProgramReport("Fuzz", "skipped", reason="no contract")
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
    name = f"fuzz_{seed}"
    with _program_file(source, f"{name}.vy", keep) as path:
        reports = run_file(path, "vyper", seed, transactions, trace=trace, ssa=ssa)
    report = reports[0] if reports else ProgramReport(name, "skipped", reason="no contract")
    return report, source


@contextmanager
def _program_file(source: str, name: str, keep: Path | None) -> Generator[Path]:
    """A file holding `source`: kept in `keep`, else in a directory removed afterwards."""
    if keep is not None:
        keep.mkdir(parents=True, exist_ok=True)
        path = keep / name
        path.write_text(source)
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="slithir-fuzz-") as directory:
        path = Path(directory) / name
        path.write_text(source)
        yield path


def report_json(report: ProgramReport) -> dict[str, object]:
    data: dict[str, object] = dict(asdict(report))
    return data
