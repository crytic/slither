from pathlib import Path

from slither import Slither
from slither.core.declarations.function import FunctionType

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


def test_fallback_receive(solc_binary_path):
    solc_path = solc_binary_path("0.6.12")
    file = Path(TEST_DATA_DIR, "fallback.sol").as_posix()
    slither = Slither(file, solc=solc_path)
    fake_fallback = slither.get_contract_from_name("FakeFallback")[0]
    real_fallback = slither.get_contract_from_name("Fallback")[0]

    assert fake_fallback.fallback_function is None
    assert fake_fallback.receive_function is None
    assert real_fallback.fallback_function.function_type == FunctionType.FALLBACK
    assert real_fallback.receive_function.function_type == FunctionType.RECEIVE


OVERRIDDEN_FALLBACK = """
contract A {
    fallback() external virtual {}
}
contract B is A {
    fallback() external override {}
}
"""


def test_entry_points_exclude_a_shadowed_fallback(slither_from_solidity_source):
    with slither_from_solidity_source(OVERRIDDEN_FALLBACK, "0.8.19") as slither:
        [b] = slither.get_contract_from_name("B")
        fallbacks = [f for f in b.functions_entry_points if f.is_fallback]
        assert [f.contract_declarer.name for f in fallbacks] == ["B"]
