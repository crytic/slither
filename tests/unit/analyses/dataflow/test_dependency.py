"""Context- and field-sensitive data dependency (crytic/slither#1742, #365, #346)."""

from slither.analyses.data_dependency.data_dependency import (
    get_dependencies,
    is_dependent,
    is_tainted,
)

ISSUE_1742 = """
contract A {
    uint a;
    uint b;

    function f(uint x) internal returns (uint) {
        return x;
    }

    function test1(uint paramA) public {
        a = f(paramA);
    }

    function test2(uint paramB) public {
        b = f(paramB);
    }
}
"""


def _names(variables) -> set[str]:
    return {v.name for v in variables}


def test_callers_of_shared_function_do_not_merge(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(ISSUE_1742) as slither:
        contract = slither.get_contract_from_name("A")[0]
        a = contract.get_state_variable_from_name("a")
        b = contract.get_state_variable_from_name("b")
        test1 = contract.get_function_from_signature("test1(uint256)")
        param_a = test1.parameters[0]
        param_b = contract.get_function_from_signature("test2(uint256)").parameters[0]
        assert is_dependent(a, param_a, contract)
        assert not is_dependent(a, param_b, contract)
        assert is_dependent(b, param_b, contract)
        assert not is_dependent(b, param_a, contract)
        assert is_dependent(a, param_a, test1)
        f = contract.get_function_from_signature("f(uint256)")
        assert _names(get_dependencies(f.parameters[0], f)) == {"paramA", "paramB"}


def test_context_insensitive_option_merges_callers(solc_binary_path, tmp_path) -> None:
    from slither import Slither

    source = tmp_path / "a.sol"
    source.write_text(ISSUE_1742)
    slither = Slither(
        source.as_posix(),
        solc=solc_binary_path("0.8.19"),
        context_insensitive_data_dependency=True,
    )
    contract = slither.get_contract_from_name("A")[0]
    a = contract.get_state_variable_from_name("a")
    test2 = contract.get_function_from_signature("test2(uint256)")
    assert a is not None and test2 is not None
    assert is_dependent(a, test2.parameters[0], contract)


NESTED = """
contract N {
    uint a;
    uint b;
    function id(uint v) internal pure returns (uint) { return v; }
    function g(uint w) internal pure returns (uint) { return id(w) + 1; }
    function pair(uint p, uint q) internal pure returns (uint, uint) { return (p, q); }
    function t1(uint x1, uint y1) public {
        a = g(x1);
        (uint l, uint r) = pair(x1, y1);
        b = r;
    }
    function t2(uint x2) public { b = g(x2) + a; }
}
"""


def test_nested_calls_and_tuples(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(NESTED) as slither:
        contract = slither.get_contract_from_name("N")[0]
        a = contract.get_state_variable_from_name("a")
        t1 = contract.get_function_from_signature("t1(uint256,uint256)")
        t2 = contract.get_function_from_signature("t2(uint256)")
        x1, y1 = t1.parameters
        x2 = t2.parameters[0]
        assert is_dependent(a, x1, t1)
        assert not is_dependent(a, x2, contract)
        r = next(v for v in t1.local_variables if v.name == "r")
        l_var = next(v for v in t1.local_variables if v.name == "l")
        assert is_dependent(r, y1, t1)
        assert not is_dependent(r, x1, t1)
        assert is_dependent(l_var, x1, t1)
        assert not is_dependent(l_var, y1, t1)
        b = contract.get_state_variable_from_name("b")
        # inter-transactional: b reads a, which t1 writes from x1
        assert is_dependent(b, x1, contract)
        assert is_dependent(b, x2, contract)


FIELDS = """
contract F {
    struct S { uint x; uint y; }
    S s;
    uint c;
    uint d;
    mapping(uint => S) m;

    function set(S storage p, uint v) internal { p.x = v; }

    function memory_fields(uint pa, uint pb) public {
        S memory loc;
        loc.x = pa;
        loc.y = pb;
        c = loc.y;
    }

    function storage_fields(uint qa) public {
        set(s, qa);
        d = s.y;
    }

    function mapping_fields(uint k, uint ma, uint mb) public {
        m[k].x = ma;
        m[k].y = mb;
    }

    function read_mapping(uint k) public view returns (uint) {
        return m[k].y;
    }
}
"""


def test_field_sensitivity(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(FIELDS) as slither:
        contract = slither.get_contract_from_name("F")[0]
        c = contract.get_state_variable_from_name("c")
        d = contract.get_state_variable_from_name("d")
        s = contract.get_state_variable_from_name("s")
        memory_fields = contract.get_function_from_signature("memory_fields(uint256,uint256)")
        pa, pb = memory_fields.parameters
        assert is_dependent(c, pb, contract)
        assert not is_dependent(c, pa, contract)
        storage_fields = contract.get_function_from_signature("storage_fields(uint256)")
        qa = storage_fields.parameters[0]
        # the write through the storage pointer reaches s.x, not s.y
        assert is_dependent(s, qa, contract)
        assert not is_dependent(d, qa, contract)
        mapping_fields = contract.get_function_from_signature(
            "mapping_fields(uint256,uint256,uint256)"
        )
        _, ma, mb = mapping_fields.parameters
        m = contract.get_state_variable_from_name("m")
        assert is_dependent(m, ma, contract)
        read_mapping = contract.get_function_from_signature("read_mapping(uint256)")
        returned = read_mapping.nodes[-1].irs_ssa[-1].values[0]
        from slither.analyses.data_dependency.data_dependency import is_dependent_ssa

        sources = get_dependencies(returned.non_ssa_version, contract)
        assert mb in sources
        assert ma not in sources
        assert is_dependent_ssa(returned, returned, contract)


RECURSION = """
contract R {
    uint c;
    function even(uint n, uint v) internal returns (uint) { if (n == 0) return v; return odd(n - 1, v); }
    function odd(uint n, uint w) internal returns (uint) { if (n == 0) return c; return even(n - 1, w); }
    function run(uint steps, uint input) public { c = even(steps, input); }
    function other(uint unrelated) public { c = c + 1; }
}
"""


def test_mutual_recursion_reaches_fixpoint(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(RECURSION) as slither:
        contract = slither.get_contract_from_name("R")[0]
        c = contract.get_state_variable_from_name("c")
        run = contract.get_function_from_signature("run(uint256,uint256)")
        steps, value = run.parameters
        unrelated = contract.get_function_from_signature("other(uint256)").parameters[0]
        assert is_dependent(c, value, run)
        assert is_dependent(c, steps, run)
        assert not is_dependent(c, unrelated, contract)
        assert is_tainted(c, contract)


UNNAMED = """
contract U {
    uint stored;
    function pick(uint, uint second) internal pure returns (uint) { return second; }
    function run(uint a, uint b) public { stored = pick(a, b); }
}
"""


def test_unnamed_parameters(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(UNNAMED) as slither:
        contract = slither.get_contract_from_name("U")[0]
        run = contract.get_function_from_signature("run(uint256,uint256)")
        stored = contract.get_state_variable_from_name("stored")
        assert run is not None and stored is not None
        a, b = run.parameters
        assert is_dependent(stored, b, contract)
        assert not is_dependent(stored, a, contract)


STORAGE_CALLS = """
contract P {
    struct S { uint x; uint y; }
    S st;
    function set(S storage p, uint v) internal { p.x = v; }
    function branches(bool c, uint a, uint b) public {
        if (c) { set(st, a); } else { set(st, b); }
    }
    function pointer(bool c, uint a, uint b) public {
        S storage p = st;
        if (c) { set(p, a); } else { set(p, b); }
    }
    function first(uint fa) public { set(st, fa); }
    function second(uint sb) public { set(st, sb); }
}
"""


def test_calls_in_branches_keep_every_stored_value(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(STORAGE_CALLS) as slither:
        contract = slither.get_contract_from_name("P")[0]
        st = contract.get_state_variable_from_name("st")
        branches = contract.get_function_from_signature("branches(bool,uint256,uint256)")
        _, a, b = branches.parameters
        assert is_dependent(st, a, branches)
        assert is_dependent(st, b, branches)
        pointer = contract.get_function_from_signature("pointer(bool,uint256,uint256)")
        _, pa, pb = pointer.parameters
        p = next(v for v in pointer.local_variables if v.name == "p")
        assert is_dependent(p, pa, pointer)
        assert is_dependent(p, pb, pointer)


def test_call_through_storage_pointer_writes_state_variable(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(STORAGE_CALLS) as slither:
        contract = slither.get_contract_from_name("P")[0]
        st = contract.get_state_variable_from_name("st")
        pointer = contract.get_function_from_signature("pointer(bool,uint256,uint256)")
        _, pa, pb = pointer.parameters
        assert is_dependent(st, pa, pointer)
        assert is_dependent(st, pb, pointer)


def test_context_insensitive_contract_merges_functions(solc_binary_path, tmp_path) -> None:
    from slither import Slither

    source = tmp_path / "p.sol"
    source.write_text(STORAGE_CALLS)
    slither = Slither(
        source.as_posix(),
        solc=solc_binary_path("0.8.19"),
        context_insensitive_data_dependency=True,
    )
    contract = slither.get_contract_from_name("P")[0]
    st = contract.get_state_variable_from_name("st")
    for signature in ("first(uint256)", "second(uint256)"):
        function = contract.get_function_from_signature(signature)
        assert function is not None and st is not None
        assert is_dependent(st, function.parameters[0], contract)


TAINT = """
contract T {
    address owner;
    function claim() public { owner = msg.sender; }
}
"""


def test_is_tainted_keeps_generic_taint_out_of_inputs(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(TAINT) as slither:
        contract = slither.get_contract_from_name("T")[0]
        owner = contract.get_state_variable_from_name("owner")
        assert is_tainted(owner, contract)
        assert not is_tainted(owner, contract, ignore_generic_taint=True)


RETURNED_POINTER = """
contract G {
    struct S { uint x; uint y; }
    S st;
    uint out;
    function get() internal view returns (S storage) { return st; }
    function via_temporary(uint a) public { get().x = a; }
    function via_local(uint b) public { S storage p = get(); p.x = b; }
    function reader() public { out = st.x; }
}
"""


def test_store_through_returned_storage_pointer(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(RETURNED_POINTER) as slither:
        contract = slither.get_contract_from_name("G")[0]
        st = contract.get_state_variable_from_name("st")
        out = contract.get_state_variable_from_name("out")
        for signature in ("via_temporary(uint256)", "via_local(uint256)"):
            function = contract.get_function_from_signature(signature)
            assert function is not None
            value = function.parameters[0]
            assert is_dependent(st, value, contract)
            assert is_dependent(out, value, contract)


REASSIGNED_PARAMETER = """
contract Q {
    struct S { uint x; }
    uint out;
    function h(S memory p) internal pure returns (uint r) { r = p.x; p = S(0); }
    function run(uint a) public { S memory s = S(a); out = h(s); }
}
"""


def test_read_through_reassigned_memory_parameter(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(REASSIGNED_PARAMETER) as slither:
        contract = slither.get_contract_from_name("Q")[0]
        out = contract.get_state_variable_from_name("out")
        run = contract.get_function_from_signature("run(uint256)")
        assert out is not None and run is not None
        assert is_dependent(out, run.parameters[0], run)
        assert is_dependent(out, run.parameters[0], contract)
