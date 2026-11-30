from pathlib import Path

from slither import Slither

TEST_DATA = Path(__file__).resolve().parent / "test_data" / "function_type"


def test_function_type_text_has_visibility_and_mutability(solc_binary_path) -> None:
    """crytic/slither#2527: `function() internal view` printed as `function()`"""
    slither = Slither(
        (TEST_DATA / "function_types.sol").as_posix(), solc=solc_binary_path("0.8.15")
    )
    (contract,) = slither.get_contract_from_name("C")
    texts = {v.name: str(v.type) for v in contract.state_variables}
    assert texts == {
        "a": "function() internal returns(uint256)",
        "b": "function() external returns(uint256)",
        "c": "function() internal view returns(uint256)",
        "d": "function(uint256) external payable",
        "e": "function() internal pure",
    }
