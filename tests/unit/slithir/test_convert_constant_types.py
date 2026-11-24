"""convert_constant_types retypes literal arguments, never the variables passed as arguments."""

from slither.slithir.operations import InternalCall, NewStructure
from slither.slithir.variables import Constant

SOURCE = """
contract C {
    struct S { int16 v; }
    function g(int16 a) internal pure returns (int16) { return a; }
    function f(uint8 x) external pure returns (int16) { return g(x); }
    function h(uint8 y) external pure returns (int16) { S memory s = S(y); return s.v; }
    function k() external pure returns (int16) { return g(1) + S(2).v; }
}
"""


def test_variable_arguments_keep_their_type(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.7.6") as slither:
        contract = slither.get_contract_from_name("C")[0]
        for name in ("f", "h"):
            function = contract.get_function_from_signature(f"{name}(uint8)")
            assert [str(p.type) for p in function.parameters] == ["uint8"]


def test_literal_arguments_take_the_parameter_type(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.7.6") as slither:
        contract = slither.get_contract_from_name("C")[0]
        function = contract.get_function_from_signature("k()")
        calls = [
            ir for ir in function.slithir_operations if isinstance(ir, (InternalCall, NewStructure))
        ]
        arguments = [arg for call in calls for arg in call.arguments]
        assert len(arguments) == 2
        assert all(isinstance(arg, Constant) and str(arg.type) == "int16" for arg in arguments)
