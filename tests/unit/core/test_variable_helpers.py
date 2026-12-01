"""Variable.non_ssa_version, Variable.is_storage_pointer and Variable.is_dynamic"""

from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.variables import Constant, LocalIRVariable, StateIRVariable

SOURCE = """
pragma solidity 0.8.19;

contract C {
    struct S { uint a; }
    S s;
    uint n;

    function f(uint x) public returns (uint) {
        S storage p = s;
        S memory m = S(x);
        p.a = m.a + x;
        n = x;
        return p.a;
    }
}
"""


def test_non_ssa_version_and_storage_pointer(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        contract = sl.get_contract_from_name("C")[0]
        function = contract.get_function_from_signature("f(uint256)")
        assert function is not None
        locals_ = {v.name: v for v in function.variables}
        for variable in [*locals_.values(), *contract.state_variables]:
            assert variable.non_ssa_version is variable
        assert locals_["p"].is_storage_pointer
        assert not locals_["m"].is_storage_pointer
        assert not locals_["x"].is_storage_pointer
        assert not contract.get_state_variable_from_name("s").is_storage_pointer
        assert Constant("1").non_ssa_version == Constant("1")
        assert not Constant("1").is_storage_pointer

        versions = [
            v
            for node in function.nodes
            for ir in node.irs_ssa
            for v in [ir.lvalue, *ir.read]
            if isinstance(v, (LocalIRVariable, StateIRVariable))
        ]
        assert {v.name for v in versions} >= {"p", "m", "x", "n"}
        for version in versions:
            base = version.non_ssa_version
            assert base is not version
            assert isinstance(base, (LocalVariable, StateVariable))
            assert not isinstance(base, (LocalIRVariable, StateIRVariable))
            assert version.is_storage_pointer == base.is_storage_pointer
            assert version.is_storage_pointer == (version.name == "p")


DYNAMIC_SOURCE = """
pragma solidity 0.8.19;

contract DynamicOrStatic {
    bytes a;
    bytes constant b = hex"00";
    uint256[] c;
    uint256[3] d;
    uint256[3][] e;

    function f(bytes calldata g, uint256 h) external {}
}
"""


def test_is_dynamic(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(DYNAMIC_SOURCE) as sl:
        contract = sl.get_contract_from_name("DynamicOrStatic")[0]
        dynamic = {v.name: v.is_dynamic for v in contract.state_variables}
        assert dynamic == {"a": True, "b": False, "c": True, "d": False, "e": True}
        function = contract.get_function_from_signature("f(bytes,uint256)")
        assert function is not None
        assert [p.is_dynamic for p in function.parameters] == [True, False]
