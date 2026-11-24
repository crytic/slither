"""`return f();` with f returning nothing returns no value."""

import pytest

from slither.slithir.operations import Return
from slither.slithir.utils.ssa_verifier import verify_function_ssa

SOURCE = """
type Int is int;
library Lib { function f(Int r) internal {} }
contract T {
    using Lib for Int;
    function g() internal {}
    function using_for_call(Int b) public { return b.f(); }
    function library_call(Int b) public { return Lib.f(b); }
    function internal_call() public { return g(); }
}
"""


@pytest.mark.parametrize("name", ["using_for_call", "library_call", "internal_call"])
def test_return_of_a_call_returning_nothing(slither_from_solidity_source, name: str) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        contract = slither.get_contract_from_name("T")[0]
        function = next(f for f in contract.functions if f.name == name)
        returns = [ir for ir in function.slithir_operations if isinstance(ir, Return)]
        assert len(returns) == 1
        assert returns[0].values == []
        assert verify_function_ssa(function) == []
