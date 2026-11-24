"""Regression tests for bugs found while typing slither/slithir/convert.py"""

from slither.core.solidity_types import ElementaryType, Type
from slither.slithir.operations import HighLevelCall, Index, Member, SolidityCall
from slither.slithir.variables import TupleVariable


def _irs(slither, contract_name: str, function_name: str):
    contract = slither.get_contract_from_name(contract_name)[0]
    function = contract.get_function_from_signature(function_name)
    return [ir for node in function.nodes for ir in node.irs]


def test_overloaded_call_with_inline_array_argument(slither_from_solidity_source):
    """An inline array argument used to crash the overload resolution ('list' has no 'type')"""
    source = """
    contract C {
        function f(uint8[2] memory a) public {}
        function f(uint8[3] memory a) public {}
        function g() public { this.f([1, 2]); }
    }
    """
    with slither_from_solidity_source(source) as slither:
        calls = [ir for ir in _irs(slither, "C", "g()") if isinstance(ir, HighLevelCall)]
        assert len(calls) == 1
        assert calls[0].function is not None
        assert calls[0].function.solidity_signature == "f(uint8[2])"


def test_enum_member_named_like_builtin_member(slither_from_solidity_source):
    """Enum values named length/balance used to crash the type propagation"""
    source = """
    contract C {
        enum E { length, balance }
        function g() public returns (E) { E a = E.length; return E.balance; }
    }
    """
    with slither_from_solidity_source(source) as slither:
        members = [ir for ir in _irs(slither, "C", "g()") if isinstance(ir, Member)]
        assert len(members) == 2
        for member in members:
            assert str(member.lvalue.type) == "C.E"


def test_abi_decode_tuple_types_are_types(slither_from_solidity_source):
    """abi.decode into a tuple with a library struct used to put a ReferenceVariable in the tuple type"""
    source = """
    library L { struct S { uint a; } }
    contract C {
        function g(bytes memory d) public returns (uint) {
            (L.S memory s, uint x) = abi.decode(d, (L.S, uint));
            (uint y, bool b) = abi.decode(d, (uint, bool));
            return s.a + x + y;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        decodes = [ir for ir in _irs(slither, "C", "g(bytes)") if isinstance(ir, SolidityCall)]
        assert len(decodes) == 2
        for decode in decodes:
            assert isinstance(decode.lvalue, TupleVariable)
            lvalue_type = decode.lvalue.type
            assert lvalue_type is None or all(isinstance(t, Type) for t in lvalue_type)
        assert [str(t) for t in decodes[1].lvalue.type] == ["uint256", "bool"]


def test_bytes_push_element_is_bytes1(slither_from_solidity_source):
    """The element pushed into bytes is a bytes1 (as for pop), not bytes"""
    source = """
    contract C {
        bytes b;
        function g() public { b.push(0x01); b.push(); b.pop(); }
    }
    """
    with slither_from_solidity_source(source) as slither:
        indexes = [ir for ir in _irs(slither, "C", "g()") if isinstance(ir, Index)]
        assert len(indexes) == 3
        for index in indexes:
            assert index.lvalue.type == ElementaryType("bytes1")
