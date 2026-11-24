import os
from pathlib import Path

from slither import Slither
from slither.utils.code_generation import (
    generate_interface,
)

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data" / "code_generation"


def test_interface_generation(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.4")

    sl = Slither(Path(TEST_DATA_DIR, "CodeGeneration.sol").as_posix(), solc=solc_path)

    actual = generate_interface(sl.get_contract_from_name("TestContract")[0])
    expected_path = Path(TEST_DATA_DIR, "TEST_generated_code.sol").as_posix()

    with open(expected_path, encoding="utf-8") as file:
        expected = file.read()

    assert actual == expected

    actual = generate_interface(sl.get_contract_from_name("TestContract")[0], unroll_structs=False)
    expected_path = os.path.join(TEST_DATA_DIR, "TEST_generated_code_not_unrolled.sol")

    with open(expected_path, encoding="utf-8") as file:
        expected = file.read()

    assert actual == expected


def test_interface_keeps_anonymous_events(slither_from_solidity_source) -> None:
    source = "contract C { event Raw(uint256 x) anonymous; event Named(uint256 x); }"
    with slither_from_solidity_source(source, "0.8.19") as slither:
        interface = generate_interface(slither.get_contract_from_name("C")[0])
        assert "    event Raw(uint256) anonymous;\n" in interface
        assert "    event Named(uint256);\n" in interface
