"""The solc pipeline (legacy or via-IR) of a compilation unit, from each kind of input."""

import json
import subprocess
from pathlib import Path

import pytest
from crytic_compile import CryticCompile
from crytic_compile.utils.zip import load_from_zip, save_to_zip

from slither import Slither
from slither.slithir.text import print_compilation_unit

SOURCE = "contract C { uint x; function f(uint a) external { x = a; } }\n"
VERSION = "0.8.28"


def _unit(slither: Slither):
    (unit,) = slither.compilation_units
    return unit


@pytest.mark.parametrize("via_ir", [True, False])
def test_solc_arguments_give_the_pipeline(via_ir: bool, tmp_path: Path, solc_binary_path) -> None:
    path = tmp_path / "c.sol"
    path.write_text(SOURCE)
    compilation = CryticCompile(
        path.as_posix(),
        solc=solc_binary_path(VERSION),
        solc_args="--via-ir" if via_ir else "",
        compile_force_framework="solc",
    )
    unit = _unit(Slither(compilation))
    assert unit.via_ir is via_ir
    assert unit.legacy_codegen is not via_ir
    header = print_compilation_unit(unit).splitlines()[0]
    assert header.endswith(f"via_ir = {str(via_ir).lower()}}}")


def _hardhat_project(root: Path, solc: str, via_ir: bool | None) -> None:
    """A Hardhat project whose build-info comes from solc's standard JSON."""
    (root / "contracts").mkdir()
    (root / "contracts" / "C.sol").write_text(SOURCE)
    (root / "hardhat.config.js").write_text("module.exports = {};\n")
    settings: dict[str, object] = {
        "outputSelection": {
            "*": {"*": ["abi", "evm.bytecode", "evm.deployedBytecode"], "": ["ast"]}
        }
    }
    if via_ir is not None:
        settings["viaIR"] = via_ir
    solc_input = {
        "language": "Solidity",
        "sources": {"contracts/C.sol": {"content": SOURCE}},
        "settings": settings,
    }
    output = subprocess.run(
        [solc, "--standard-json"],
        input=json.dumps(solc_input),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    build_info = {
        "_format": "hh-sol-build-info-1",
        "id": "unit",
        "solcVersion": VERSION,
        "solcLongVersion": VERSION,
        "input": solc_input,
        "output": json.loads(output),
    }
    directory = root / "artifacts" / "build-info"
    directory.mkdir(parents=True)
    (directory / "unit.json").write_text(json.dumps(build_info))


# Foundry reads build-info with the same parser (hardhat_like_parsing)
@pytest.mark.parametrize(("via_ir", "expected"), [(True, True), (False, False), (None, False)])
def test_build_info_gives_the_pipeline(
    via_ir: bool | None, expected: bool, tmp_path: Path, solc_binary_path
) -> None:
    """A build-info without settings.viaIR was compiled with solc's default, legacy."""
    _hardhat_project(tmp_path, solc_binary_path(VERSION), via_ir)
    compilation = CryticCompile(
        tmp_path.as_posix(),
        compile_force_framework="hardhat",
        # crytic-compile types its options as strings and tests their truthiness
        hardhat_ignore_compile="true",
        npx_disable="true",
    )
    assert _unit(Slither(compilation)).via_ir is expected


def test_standard_export_never_claims_legacy(tmp_path: Path, solc_binary_path) -> None:
    """crytic-compile 0.4.2's standard export drops via_ir: the pipeline becomes unknown (None),
    and SlithIR follows solc's default, legacy (crytic-compile-patches/0001 keeps it)."""
    path = tmp_path / "c.sol"
    path.write_text(SOURCE)
    compilation = CryticCompile(
        path.as_posix(),
        solc=solc_binary_path(VERSION),
        solc_args="--via-ir",
        compile_force_framework="solc",
    )
    archive = tmp_path / "export.zip"
    save_to_zip([compilation], archive.as_posix())
    unit = _unit(Slither(load_from_zip(archive.as_posix())[0]))
    assert unit.via_ir is not False
    if unit.via_ir is None:
        assert unit.legacy_codegen
        assert "via_ir" not in print_compilation_unit(unit).splitlines()[0]
