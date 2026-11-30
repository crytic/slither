"""Regression tests for slither-flat (Flattening): its source patches and its output."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from slither import Slither
from slither.tools.flattening.flattening import Flattening, Strategy

SOURCE = """
pragma solidity 0.8.19;
library L {
    function f(uint a) external pure returns (uint) { return a; }
    function g(uint a) public pure returns (uint) { return a; }
}
contract C {
    uint private x;
    function h(uint[] calldata a) external returns (uint) { assert(a.length > 0); return a[0]; }
}
"""


def _patched(slither_from_solidity_source, contract_name: str, **kwargs: Any) -> str:
    with slither_from_solidity_source(SOURCE) as sl:
        cu = sl.compilation_units[0]
        flat = Flattening(cu, **kwargs)
        return flat._source_codes[cu.get_contract_from_name(contract_name)[0]]


def test_external_to_public(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "C", external_to_public=True)
    assert "function h(uint[] memory a) public returns" in code


def test_convert_library_to_internal(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "L", convert_library_to_internal=True)
    assert "function f(uint a) internal pure" in code
    assert "function g(uint a) internal pure" in code


def test_private_to_internal(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "C", private_to_internal=True)
    assert "uint internal x;" in code


def test_remove_assert(slither_from_solidity_source) -> None:
    code = _patched(slither_from_solidity_source, "C", remove_assert=True)
    assert " // assert(a.length > 0)" in code


# The derived contract's file sorts first, so the declaration order puts it before its base
DERIVED = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
import "./Z_Base.sol";
contract Token is Initializable {
    uint256 public x;
    function init() external initializer { x = 1; }
    function a(uint256[] calldata v) external { x = v.length; }
}
"""
BASE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
abstract contract Initializable {
    bool internal initialized;
    modifier initializer() { require(!initialized); initialized = true; _; }
}
"""


@pytest.mark.parametrize(
    ("strategy", "target"),
    [(Strategy.MostDerived, None), (Strategy.OneFile, None), (Strategy.OneFile, "Token")],
    ids=["most-derived", "one-file", "contract"],
)
def test_flattened_output_compiles(
    strategy: Strategy, target: str | None, tmp_path: Path, solc_binary_path
) -> None:
    """crytic/slither#2752, #2130: a base was written after the contract inheriting from it.
    crytic/slither#2749, #2750: --convert-external crashed; the output had no SPDX line"""
    solc = solc_binary_path("0.8.24")
    (tmp_path / "A_Token.sol").write_text(DERIVED)
    (tmp_path / "Z_Base.sol").write_text(BASE)
    slither = Slither(str(tmp_path / "A_Token.sol"), solc=solc)
    flat = Flattening(
        slither.compilation_units[0], external_to_public=True, export_path=str(tmp_path / "out")
    )
    exported = tmp_path / "flat.json"
    flat.export(strategy, target=target, json=str(exported))

    contents = list(json.loads(exported.read_text()).values())
    assert contents
    for content in contents:
        assert content.startswith("// SPDX-License-Identifier: MIT\n")
        assert content.index("abstract contract Initializable") < content.index("contract Token")
        assert "function a(uint256[] memory v) public" in content
        flattened = tmp_path / "flattened.sol"
        flattened.write_text(content)
        result = subprocess.run([solc, str(flattened)], capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stderr
