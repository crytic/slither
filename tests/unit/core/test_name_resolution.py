from pathlib import Path

from slither import Slither
from slither.core.declarations.solidity_variables import SolidityCustomRevert
from slither.slithir.operations import SolidityCall


TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"
NAME_RESOLUTION_TEST_ROOT = Path(TEST_DATA_DIR, "name_resolution")


def _sort_references_lines(refs: list) -> list:
    return sorted([ref.lines[0] for ref in refs])


def test_name_resolution_compact(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(
        Path(NAME_RESOLUTION_TEST_ROOT, "shadowing_compact.sol").as_posix(), solc=solc_path
    )
    contract = slither.get_contract_from_name("B")[0]
    x = contract.get_state_variable_from_name("x")
    assert _sort_references_lines(x.references) == [5]


def test_name_resolution_legacy_post_0_5_0(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.5.0")
    slither = Slither(
        Path(NAME_RESOLUTION_TEST_ROOT, "shadowing_legacy_post_0_5_0.sol").as_posix(),
        solc=solc_path,
    )
    contract = slither.get_contract_from_name("B")[0]
    x = contract.get_state_variable_from_name("x")
    assert _sort_references_lines(x.references) == [5]


def test_name_resolution_legacy_pre_0_5_0(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.4.12")
    slither = Slither(
        Path(NAME_RESOLUTION_TEST_ROOT, "shadowing_legacy_pre_0_5_0.sol").as_posix(),
        solc=solc_path,
        force_legacy=True,
    )
    contract = slither.get_contract_from_name("B")[0]
    function = contract.get_function_from_signature("a()")
    x = function.get_local_variable_from_name("x")
    assert _sort_references_lines(x.references) == [5]


def test_top_level_custom_error_with_contract_parameter(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.27")
    slither = Slither(
        Path(NAME_RESOLUTION_TEST_ROOT, "top_level_custom_error.sol").as_posix(), solc=solc_path
    )
    contract = slither.get_contract_from_name("C")[0]
    for name in ("revertWithError", "requireWithError"):
        function = contract.get_function_from_signature(f"{name}(address)")
        errors = [
            ir.function.custom_error.name
            for ir in function.slithir_operations
            if isinstance(ir, SolidityCall) and isinstance(ir.function, SolidityCustomRevert)
        ]
        assert errors == ["NotWhitelisted"], name


def test_top_level_custom_errors_with_same_solidity_signature(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.27")
    slither = Slither(
        Path(NAME_RESOLUTION_TEST_ROOT, "custom_error_same_signature.sol").as_posix(),
        solc=solc_path,
    )
    function = slither.get_contract_from_name("C")[0].get_function_from_signature("f(address)")
    errors = [
        ir.function.custom_error.full_name
        for ir in function.slithir_operations
        if isinstance(ir, SolidityCall) and isinstance(ir.function, SolidityCustomRevert)
    ]
    assert errors == ["Bad(address)"]
