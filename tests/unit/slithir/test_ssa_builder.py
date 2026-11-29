"""SSA construction of writes through references and storage pointers"""

from slither import Slither
from slither.core.declarations import Function
from slither.slithir.operations import Delete, Member, Phi, PhiCallback
from slither.slithir.utils.ssa_verifier import verify_function_ssa
from slither.slithir.variables import LocalIRVariable, StateIRVariable


def _function(slither: Slither, signature: str) -> Function:
    function = slither.get_contract_from_name("C")[0].get_function_from_signature(signature)
    assert function is not None
    return function


def _phis_defining(function: Function, name: str) -> list[Phi]:
    return [
        ir
        for node in function.nodes
        for ir in node.irs_ssa
        if isinstance(ir, Phi) and not isinstance(ir, PhiCallback) and ir.lvalue.name == name
    ]


def test_store_merges_the_version_left_by_a_call_in_the_index(
    slither_from_solidity_source,
) -> None:
    """In s.arr[g()] = 1, the store updates the version of s that g() left"""
    source = """
    contract C {
        struct S { uint x; uint[] arr; }
        S s;
        function g() internal returns (uint) { s.x = 2; return 0; }
        function f() public returns (uint) {
            s.arr[g()] = 1;
            return s.x;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = _function(slither, "f()")
        assert verify_function_ssa(f) == []
        [callback] = [ir for node in f.nodes for ir in node.irs_ssa if isinstance(ir, PhiCallback)]
        [store_phi] = [phi for phi in _phis_defining(f, "s") if phi.node is callback.node]
        assert store_phi.rvalues == [callback.lvalue]


def test_delete_through_storage_pointer_updates_the_pointed_state(
    slither_from_solidity_source,
) -> None:
    """delete p.arr keeps what p points to, and versions the state p points to"""
    source = """
    contract C {
        struct S { uint x; uint[] arr; }
        S a;
        function f(uint v) public returns (uint) {
            S storage p = a;
            delete p.arr;
            p.x = v;
            return a.x;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = _function(slither, "f(uint256)")
        assert verify_function_ssa(f) == []
        [delete] = [ir for node in f.nodes for ir in node.irs_ssa if isinstance(ir, Delete)]
        pointer = delete.lvalue
        assert isinstance(pointer, LocalIRVariable)
        assert {str(v.name) for v in pointer.refers_to} == {"a"}
        # Weak updates of a through p: by the delete, then by the store p.x = v
        by_delete, by_store = [
            phi
            for phi in _phis_defining(f, "a")
            if any(isinstance(v, LocalIRVariable) for v in phi.rvalues)
        ]
        assert by_delete.node is delete.node
        assert by_delete.rvalues[1] is pointer
        assert by_store.rvalues[0] is by_delete.lvalue
        [read] = [ir for ir in f.nodes[-1].irs_ssa if isinstance(ir, Member)]
        assert isinstance(read.variable_left, StateIRVariable)
        assert read.variable_left is by_store.lvalue


def test_state_variable_merged_only_where_it_is_read(slither_from_solidity_source) -> None:
    """A state variable gets a block parameter at a join only if the function reads it later"""
    source = """
    contract C {
        uint s;
        uint t;
        function f(bool c) public returns (uint) {
            if (c) { s = 1; t = 1; }
            return t;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = _function(slither, "f(bool)")
        assert verify_function_ssa(f) == []
        params = [param.name for node in f.nodes for param in node.ssa_block_params]
        assert params == ["t"]


def test_calls_do_not_version_constants_nor_immutables(slither_from_solidity_source) -> None:
    """A call can change neither a constant nor, outside a constructor, an immutable"""
    source = """
    contract B {
        uint immutable i;
        constructor(uint v) { i = v; }
    }
    contract C is B {
        uint constant K = 3;
        uint immutable j;
        uint s;
        constructor() B(4) { j = i + 1; }
        function g() internal { s += 1; }
        function f() public returns (uint) {
            g();
            return K + i + j + s;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = _function(slither, "f()")
        assert verify_function_ssa(f) == []
        callbacks = [ir for node in f.nodes for ir in node.irs_ssa if isinstance(ir, PhiCallback)]
        assert [callback.lvalue.name for callback in callbacks] == ["s"]
        constructor = _function(slither, "constructor()")
        assert verify_function_ssa(constructor) == []
