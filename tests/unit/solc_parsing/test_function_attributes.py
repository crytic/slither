"""The attributes a function declaration states are known before its header is analyzed."""

from pathlib import Path

from crytic_compile import CryticCompile

from slither import Slither

TEST_DATA = Path(__file__).resolve().parent / "test_data"


def test_body_using_a_function_analyzed_later(solc_binary_path) -> None:
    """Splitting a ternary in the legacy pipeline orders the arguments of a call of an
    attached library function by its visibility, before that library is analyzed."""
    path = TEST_DATA / "attached_before_analyzed.sol"
    compilation = CryticCompile(
        path.as_posix(), solc=solc_binary_path("0.8.28"), compile_force_framework="solc"
    )
    slither = Slither(compilation)
    (library_b,) = slither.get_contract_from_name("B")
    g = library_b.get_function_from_signature("g(uint256,uint256)")
    h = library_b.get_function_from_signature("h(uint256)")
    assert g is not None and h is not None
    assert (g.visibility, g.view) == ("internal", False)
    assert (h.visibility, h.view, h.pure) == ("external", True, False)
