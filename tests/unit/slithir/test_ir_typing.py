"""The lvalue type each operation declares (OperationWithLValue[L]) holds at runtime, in the
IR and in SSA, and narrows statically"""

from types import UnionType
from typing import assert_type, get_args, get_origin

from slither.core.declarations.function import Function

from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Binary,
    Catch,
    HighLevelCall,
    Index,
    Length,
    Member,
    Operation,
    OperationWithLValue,
)
from slither.slithir.variables.reference import ReferenceVariable

SOURCE = """
pragma solidity 0.8.19;

interface I {
    function g() external returns (uint);
}

library L {
    function inc(uint x) internal pure returns (uint) { return x + 1; }
    function ext(uint x) public pure returns (uint) { return x; }
}

contract D {}

contract C {
    using L for uint;

    struct S { uint a; uint[] b; }
    enum E { A, B }

    S s;
    uint[] arr;
    mapping(uint => uint) m;
    function(uint) internal pure returns (uint) fp;

    function h(uint x) internal pure returns (uint, uint) { return (x, x); }

    function f(uint x, I i) public {
        uint y = x * 2 + 1;
        bool b = !(y > 3);
        s.a = y;
        arr.push(y);
        arr[0] = arr.length;
        m[y] = uint(E.B);
        delete arr[0];
        (uint p, uint q) = h(x);
        uint8 z = uint8(p + q);
        uint[2] memory lit = [uint(1), 2];
        uint[] memory dyn = new uint[](z);
        bytes memory raw = new bytes(3);
        S memory t = S(lit[0], dyn);
        D d = new D();
        y = i.g();
        y = y.inc();
        y = L.ext(y);
        fp = L.inc;
        y = fp(y);
        emit Used(b, t.a, keccak256(raw), address(d).code.length, 0);
    }

    function calls(bytes calldata data, I i, address payable to) public payable {
        uint y;
        (bool ok, ) = to.call{value: 1}("");
        ok = to.send(1);
        to.transfer(1);
        bytes calldata slice = data[1:];
        uint size;
        assembly {
            size := extcodesize(to)
        }
        try i.g() returns (uint r) {
            y = r;
        } catch Error(string memory reason) {
            emit Failed(reason);
        } catch (bytes memory reason) {
            emit Raw(reason);
        }
        emit Used(ok, y, 0, size, slice.length);
    }

    event Failed(string);
    event Raw(bytes);
    event Used(bool, uint, bytes32, uint, uint);
}
"""


def _declared_lvalue_type(ir: Operation) -> type | UnionType:
    """L of the OperationWithLValue[L] base of the class of ir"""
    for klass in type(ir).__mro__:
        for base in klass.__dict__.get("__orig_bases__", ()):
            if get_origin(base) is OperationWithLValue:
                return get_args(base)[0]
    raise AssertionError(f"{type(ir).__name__} declares no lvalue type")


def _checked_operations(functions: list[Function]) -> set[str]:
    """Check the lvalue of every operation of functions against its declared type, in the IR
    and in SSA; return the names of the classes checked"""
    seen: set[str] = set()
    for function in functions:
        for node in function.nodes:
            for ir in [*node.irs, *node.irs_ssa]:
                if not isinstance(ir, OperationWithLValue):
                    assert ir.lvalue is None
                    continue
                declared = _declared_lvalue_type(ir)
                assert isinstance(ir.lvalue, declared), f"{ir}: {declared}"
                seen.add(type(ir).__name__)
    return seen


def test_lvalue_has_declared_type(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        seen = _checked_operations(sl.get_contract_from_name("C")[0].functions)
    expected = {
        "Assignment",
        "Binary",
        "Catch",
        "CodeSize",
        "Delete",
        "HighLevelCall",
        "Index",
        "IndexRange",
        "InitArray",
        "InternalCall",
        "InternalDynamicCall",
        "Length",
        "LibraryCall",
        "LowLevelCall",
        "Member",
        "NewArray",
        "NewContract",
        "NewElementaryType",
        "NewStructure",
        "Send",
        "SolidityCall",
        "TypeConversion",
        "Unary",
        "Unpack",
    }
    assert expected <= seen, expected - seen


def _static_narrowing(ir: Operation) -> None:
    """Checked by ty, not run"""
    if isinstance(ir, (Member, Index, Length)):
        assert_type(ir.lvalue, ReferenceVariable)
    if isinstance(ir, Binary):
        assert_type(ir.lvalue, Variable)
    if isinstance(ir, HighLevelCall):
        assert_type(ir.lvalue, Variable | None)
    if isinstance(ir, Catch):
        assert_type(ir.lvalue, LocalVariable | None)
    assert_type(ir.lvalue, Variable | None)
