from pathlib import Path

import pytest
from crytic_compile import CryticCompile
from crytic_compile.platform.exceptions import InvalidCompilation

from slither.vyper_parsing.compilation import (
    MIN_VYPER_VERSION,
    VyperPlatform,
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
