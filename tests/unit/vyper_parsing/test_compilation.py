from pathlib import Path
from typing import Any

import crytic_compile
import pytest
from crytic_compile import CryticCompile
from crytic_compile.platform.exceptions import InvalidCompilation
from crytic_compile.platform.solc_standard_json import SolcStandardJson
from crytic_compile.platform.vyper import VyperStandardJson

from slither.vyper_parsing import compilation
from slither.vyper_parsing.compilation import (
    MIN_VYPER_VERSION,
    VyperPlatform,
    compile_targets,
    parse_vyper_version,
    vyper_platform_for,
)
from slither.vyper_parsing.compilation import _runtime_source_map as runtime_source_map


@pytest.mark.parametrize(
    ("text", "supported"),
    [
        ("0.4.3+commit.bff19ea2", True),
        ("0.4.0+commit.e9db8d9", True),
        ("0.5.0b2+commit.e1557a51", True),
        ("0.3.10+commit.91361694", False),
        ("0.3.7+commit.6020b8bb", False),
        ("0.2.16", False),
    ],
)
def test_minimum_vyper_version(text: str, supported: bool) -> None:
    assert parse_vyper_version(text).is_supported is supported


def test_pre_release_version() -> None:
    version = parse_vyper_version("0.5.0b2+commit.e1557a51")
    assert (version.major, version.minor, version.patch) == (0, 5, 0)
    assert version.pre_release == "b2"


def test_old_vyper_is_rejected(tmp_path: Path) -> None:
    fake_vyper = tmp_path / "vyper"
    fake_vyper.write_text("#!/bin/sh\necho 0.3.10+commit.91361694\n")
    fake_vyper.chmod(0o755)
    target = tmp_path / "c.vy"
    target.write_text("x: uint256\n")
    with pytest.raises(InvalidCompilation) as error:
        CryticCompile(VyperPlatform(target), vyper=str(fake_vyper))
    minimum = ".".join(str(x) for x in MIN_VYPER_VERSION)
    assert f"requires Vyper >= {minimum}" in str(error.value)


def test_runtime_source_map_of_vyper_04() -> None:
    # Vyper >= 0.4 returns an object; its solc-style string is `pc_pos_map_compressed`
    assert runtime_source_map({"pc_pos_map_compressed": "0:1:0;2:3:0", "pc_pos_map": {}}) == [
        "0:1:0",
        "2:3:0",
    ]
    assert runtime_source_map("0:1:0") == ["0:1:0"]
    assert runtime_source_map("") == []


def test_platform_selection(tmp_path: Path) -> None:
    target = tmp_path / "c.vy"
    target.write_text("x: uint256\n")
    assert isinstance(vyper_platform_for(str(target), {}), VyperPlatform)
    assert vyper_platform_for(str(target), {"vyper_ignore": True}) is None
    assert vyper_platform_for(str(target), {"compile_force_framework": "solc"}) is None
    assert vyper_platform_for(str(tmp_path / "missing.vy"), {}) is None
    assert vyper_platform_for(str(tmp_path / "c.sol"), {}) is None


class _RecordedCompilation:
    """Stands for a CryticCompile, recording its target instead of compiling it."""

    def __init__(self, target: Any, **_kwargs: Any) -> None:
        self.target = target


def _compiled_targets(target: Path, kwargs: dict[str, Any]) -> list[Any]:
    targets: list[Any] = []
    for compiled in compile_targets(str(target), kwargs):
        assert isinstance(compiled, _RecordedCompilation)
        targets.append(compiled.target)
    return targets


@pytest.fixture
def recorded_compilations(monkeypatch: pytest.MonkeyPatch) -> None:
    def compile_all(target: str, **kwargs: Any) -> list[_RecordedCompilation]:
        return [_RecordedCompilation(f"compile_all:{Path(target).name}", **kwargs)]

    monkeypatch.setattr(crytic_compile, "CryticCompile", _RecordedCompilation)
    monkeypatch.setattr(crytic_compile, "compile_all", compile_all)


@pytest.mark.usefixtures("recorded_compilations")
def test_directory_targets(tmp_path: Path) -> None:
    (tmp_path / "a.sol").write_text("")
    (tmp_path / "b.vy").write_text("")
    solidity, vyper = _compiled_targets(tmp_path, {})
    assert solidity == str(tmp_path / "a.sol")
    assert isinstance(vyper, VyperPlatform)
    assert _compiled_targets(tmp_path, {"vyper_ignore": True}) == [f"compile_all:{tmp_path.name}"]


@pytest.mark.usefixtures("recorded_compilations")
def test_directory_of_a_framework_is_compiled_by_the_framework(tmp_path: Path) -> None:
    (tmp_path / "foundry.toml").write_text("")
    (tmp_path / "b.vy").write_text("")
    assert _compiled_targets(tmp_path, {}) == [f"compile_all:{tmp_path.name}"]


@pytest.mark.usefixtures("recorded_compilations")
def test_directory_with_solc_standard_json(tmp_path: Path) -> None:
    (tmp_path / "a.sol").write_text("")
    (tmp_path / "b.sol").write_text("")
    (tmp_path / "c.vy").write_text("")
    solidity, vyper = _compiled_targets(tmp_path, {"solc_standard_json": True})
    assert isinstance(solidity, SolcStandardJson)
    assert isinstance(vyper, VyperPlatform)


def _fake_vyper(tmp_path: Path, version: str) -> Path:
    fake_vyper = tmp_path / "vyper"
    fake_vyper.write_text(f"#!/bin/sh\necho {version}\n")
    fake_vyper.chmod(0o755)
    return fake_vyper


def test_compiles_with_crytic_compile_when_supported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    options: list[dict[str, Any]] = []

    def crytic_compile_platform(_self: VyperStandardJson, _cc: Any, **kwargs: Any) -> None:
        options.append(kwargs)

    monkeypatch.setattr(compilation, "CRYTIC_COMPILE_COMPILES_MODULES", True)
    monkeypatch.setattr(VyperStandardJson, "compile", crytic_compile_platform)
    target = tmp_path / "c.vy"
    target.write_text("x: uint256\n")
    fake_vyper = _fake_vyper(tmp_path, "0.4.3+commit.bff19ea2")
    CryticCompile(VyperPlatform(target), vyper=str(fake_vyper))
    assert options == [{"vyper": str(fake_vyper), "vyper_enable_decimals": True}]


_MODULE = """
owner: public(address)

@internal
def check_owner():
    assert msg.sender == self.owner
"""

_MAIN = """
from ethereum.ercs import IERC20
import ownable
from . import IVault

initializes: ownable
exports: ownable.owner

token: public(IERC20)
rate: decimal

@external
def deposit(vault: IVault, amount: uint256):
    ownable.check_owner()
    extcall vault.deposit(amount)
"""


def _compiled(target: Path) -> dict[str, Any]:
    unit = next(iter(CryticCompile(VyperPlatform(target)).compilation_units.values()))
    return {
        "version": unit.compiler_version.version,
        "asts": {Path(path).name: ast for path, ast in unit.asts.items()},
        "contracts": {
            Path(filename.absolute).name: {
                name: (
                    source_unit.abi(name),
                    source_unit.bytecode_init(name),
                    source_unit.bytecode_runtime(name),
                    source_unit.srcmap_runtime(name),
                )
                for name in source_unit.contracts_names
            }
            for filename, source_unit in unit.source_units.items()
        },
    }


@pytest.mark.skipif(
    not compilation.CRYTIC_COMPILE_COMPILES_MODULES,
    reason="the installed crytic-compile does not compile Vyper modules",
)
def test_crytic_compile_matches_the_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "ownable.vy").write_text(_MODULE)
    (tmp_path / "IVault.vyi").write_text("@external\ndef deposit(amount: uint256):\n    ...\n")
    target = tmp_path / "main.vy"
    target.write_text(_MAIN)

    with_crytic_compile = _compiled(target)
    monkeypatch.setattr(compilation, "CRYTIC_COMPILE_COMPILES_MODULES", False)
    fallback = _compiled(target)

    assert set(with_crytic_compile["asts"]) == {"main.vy", "ownable.vy", "IVault.vyi", "IERC20.vyi"}
    assert with_crytic_compile == fallback


@pytest.mark.usefixtures("recorded_compilations")
def test_directory_compiles_the_vyper_files_no_other_imports(tmp_path: Path) -> None:
    """A module imported elsewhere is analyzed with its importers (alone, a module that
    `uses:` another one does not compile); subdirectories are searched too."""
    (tmp_path / "pkg" / "mocks").mkdir(parents=True)
    (tmp_path / "pkg" / "lib.vy").write_text("x: uint256\n")
    (tmp_path / "pkg" / "other.vy").write_text("y: uint256\n")
    (tmp_path / "pkg" / "mocks" / "lib_mock.vy").write_text("from .. import lib\n")
    (tmp_path / "pkg" / "mocks" / "both.vy").write_text("from pkg import other as o\n")
    (tmp_path / "foundry.toml").write_text("")
    targets = _compiled_targets(tmp_path, {"compile_force_framework": "vyper"})
    assert all(isinstance(t, VyperPlatform) for t in targets)
    assert sorted(Path(t.target).name for t in targets) == ["both.vy", "lib_mock.vy"]
    assert all(t.search_paths == [tmp_path] for t in targets)
