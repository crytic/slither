"""solc's JSON as a target (crytic/slither#864, #1003, #2501, #2777): standard JSON input is
compiled, solc's output (standard JSON, combined JSON, a build-info) is loaded as it is."""

import json
import subprocess
from pathlib import Path

import pytest

from slither import Slither
from slither.detectors.variables.unused_state_variables import UnusedStateVars
from slither.exceptions import SlitherError
from slither.solc_parsing.compiler_output import SolcOutput, solc_json_platform_for

SOURCE = """pragma solidity ^0.{minor}.0;
contract A {{ uint unused; uint used; function f() public view returns (uint) {{ return used; }} }}
"""


def _standard_input(selection: list[str]) -> dict:
    return {
        "language": "Solidity",
        "sources": {"A.sol": {"urls": ["A.sol"]}},
        "settings": {"outputSelection": {"*": {"*": selection, "": ["ast"]}}},
    }


def _write(directory: Path, name: str, data: object) -> str:
    path = directory / name
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path.as_posix()


def _solc(solc: str, directory: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        [solc, *args], cwd=directory, input=stdin, capture_output=True, text=True, check=True
    ).stdout


def _unused(target: str, solc: str) -> list[str]:
    slither = Slither(target, solc=solc)
    slither.register_detector(UnusedStateVars)
    return [r["elements"][0]["name"] for r in slither.run_detectors()[0]]


@pytest.fixture(name="project")
def fixture_project(tmp_path: Path) -> Path:
    (tmp_path / "A.sol").write_text(SOURCE.format(minor=8))
    return tmp_path


@pytest.mark.parametrize(
    "selection", [[], ["abi", "evm.bytecode", "evm.deployedBytecode", "metadata"]]
)
def test_standard_json_output(project: Path, solc_binary_path, selection: list[str]) -> None:
    """With only the ASTs, or with the contracts; the version is the metadata's, or solc's"""
    solc = solc_binary_path("0.8.20")
    output = _solc(solc, project, "--standard-json", stdin=json.dumps(_standard_input(selection)))
    target = _write(project, "out.json", output)
    assert isinstance(solc_json_platform_for(target, {}), SolcOutput)
    assert _unused(target, solc) == ["unused"]


def test_standard_json_input_is_compiled(
    project: Path, solc_binary_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """solc reads the sources the input names from the directory it runs in. crytic-compile
    parses the output it asks for, which needs the bytecode selected"""
    monkeypatch.chdir(project)
    selection = ["abi", "evm.bytecode", "evm.deployedBytecode"]
    target = _write(project, "in.json", _standard_input(selection))
    assert _unused(target, solc_binary_path("0.8.20")) == ["unused"]


@pytest.mark.parametrize("version", ["0.8.20", "0.4.25"])
def test_combined_json(tmp_path: Path, solc_binary_path, version: str) -> None:
    (tmp_path / "A.sol").write_text(SOURCE.format(minor=int(version.split(".")[1])))
    solc = solc_binary_path(version)
    output = _solc(solc, tmp_path, "--combined-json", "abi,ast,bin,bin-runtime,srcmap", "A.sol")
    target = _write(tmp_path, "combined.json", output)
    assert _unused(target, "solc-that-is-not-run") == ["unused"]


def test_build_info(project: Path, solc_binary_path) -> None:
    """A Hardhat/Foundry build-info gives the version and wraps the output"""
    solc = solc_binary_path("0.8.20")
    standard_input = _standard_input(["abi"])
    output = json.loads(_solc(solc, project, "--standard-json", stdin=json.dumps(standard_input)))
    info = {"solcVersion": "0.8.20", "input": standard_input, "output": output}
    target = _write(project, "build-info.json", info)
    assert _unused(target, "solc-that-is-not-run") == ["unused"]


def test_missing_source_is_an_error(project: Path, solc_binary_path) -> None:
    solc = solc_binary_path("0.8.20")
    output = _solc(solc, project, "--standard-json", stdin=json.dumps(_standard_input([])))
    target = _write(project, "out.json", output)
    (project / "A.sol").unlink()
    with pytest.raises(SlitherError, match=r"Unknown file: A\.sol"):
        Slither(target, solc=solc)


def test_other_json_is_left_to_crytic_compile(tmp_path: Path) -> None:
    assert solc_json_platform_for(_write(tmp_path, "x.json", {"a": 1}), {}) is None
    assert solc_json_platform_for(_write(tmp_path, "x.json", "[1]"), {}) is None
    target = _write(tmp_path, "y.json", _standard_input([]))
    assert solc_json_platform_for(target, {"compile_force_framework": "hardhat"}) is None
