from pathlib import Path

import pytest

from slither import Slither

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"

# Modules are compiled through the contract that imports them (modules/main.vy)
ALL_TESTS = sorted(TEST_DATA_DIR.glob("*.vy")) + [TEST_DATA_DIR / "modules" / "main.vy"]


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    test_cases: list[tuple[str, str]] = []
    for test_file in ALL_TESTS:
        sl = Slither(test_file.as_posix())
        for contract in sl.contracts:
            if contract.is_interface:
                continue
            for function in contract.functions:
                # A module's functions are analyzed in each contract that includes them
                name = function.canonical_name
                if function.contract_declarer != contract:
                    name = f"{contract.name}:{name}"
                test_cases.append((name, function.slithir_cfg_to_dot_str()))

    metafunc.parametrize("test_case", test_cases, ids=lambda x: x[0])


def test_vyper_cfgir(test_case: tuple[str, str], snapshot) -> None:
    assert snapshot() == test_case[1]
