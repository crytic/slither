from pathlib import Path
from crytic_compile import CryticCompile
from crytic_compile.platform.solc_standard_json import SolcStandardJson

from slither import Slither
from slither.core.declarations.solidity_variables import SolidityCustomRevert
from slither.slithir.operations import SolidityCall

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"
SCOPE_RENAMING_TEST_DATA_DIR = Path(TEST_DATA_DIR, "scope_with_renaming")
SCOPE_RENAMING_COLLISION_TEST_DATA_DIR = Path(TEST_DATA_DIR, "scope_with_renaming_collision")


# https://github.com/crytic/slither/issues/2454
def test_find_variable_scope_with_renaming(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.24")
    standard_json = SolcStandardJson()
    for source_file in SCOPE_RENAMING_TEST_DATA_DIR.rglob("**/*.sol"):
        standard_json.add_source_file(Path(source_file).as_posix())
    compilation = CryticCompile(standard_json, solc=solc_path)
    Slither(compilation, disallow_partial=True)


# https://github.com/crytic/slither/issues/3163
def test_find_variable_scope_with_renaming_collision(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.28")
    standard_json = SolcStandardJson()
    for source_file in SCOPE_RENAMING_COLLISION_TEST_DATA_DIR.rglob("**/*.sol"):
        standard_json.add_source_file(Path(source_file).as_posix())
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation, disallow_partial=True)

    vault = slither.get_contract_from_name("Vault")[0]

    def reverted_errors(func_name: str) -> list[tuple[str, str]]:
        func = vault.get_function_from_signature(func_name)
        return [
            (
                ir.function.custom_error.name,
                Path(ir.function.custom_error.contract.source_mapping.filename.short).name,
            )
            for ir in func.slithir_operations
            if isinstance(ir, SolidityCall) and isinstance(ir.function, SolidityCustomRevert)
        ]

    assert reverted_errors("check(bool)") == [("NotOwner", "ErrorsA.sol")]
    assert reverted_errors("pause()") == [("Paused", "ErrorsB.sol")]

    withdraw = vault.get_function_from_signature("withdraw()")
    assert withdraw.low_level_calls
    assert [v.name for v in withdraw.state_variables_written] == ["balances"]
