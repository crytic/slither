"""Contracts built from the typed AST, in both AST flavors."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.core.declarations import Contract


SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


def test_library_before_0_4_12(slither_from_solidity_source: SlitherFromSource) -> None:
    # The legacy AST of solc < 0.4.12 has no contractKind
    source = """
    library L {
        function f() {}
    }
    contract C {}
    """
    with slither_from_solidity_source(source, "0.4.11", legacy=True) as slither:
        library: Contract = slither.get_contract_from_name("L")[0]
        contract: Contract = slither.get_contract_from_name("C")[0]
        assert library.is_library
        assert library.contract_kind == "library"
        assert not contract.is_library
