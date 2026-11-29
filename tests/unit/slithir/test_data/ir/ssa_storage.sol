// test_storage_refers_to: Test the storage aspects of the SSA IR
   contract StorageRefersTo{

    struct St{
        int v;
    }

    St state0;
    St state1;

    function f() public{
        St storage s = state0;
        if(true){
            s = state1;
        }
        s.v = 10;
    }
}

// test_memory_array
contract MemoryArray {
    struct A {
        uint val1;
        uint val2;
    }

    function test_array() internal {
        A[] memory a= new A[](4);
        // Create REF_0 -> a_1[2]
        accept_array_entry(a[2]);

        // Create REF_1 -> a_1[3]
        accept_array_entry(a[3]);

        A memory alocal;
        accept_array_entry(alocal);

    }

    // val_1 = ϕ(val_0, REF_0, REF_1, alocal_1)
    // val_0 is an unknown external value
    function accept_array_entry(A memory val) public returns (uint) {
        uint zero = 0;
        b(zero);
        // Create REF_2 -> val_1.val1
        return b(val.val1);
    }

    function b(uint arg) public returns (uint){
        // arg_1 = ϕ(arg_0, zero_1, REF_2)
        return arg + 1;
    }
}

// test_storage_array
contract StorageArray {
    struct A {
        uint val1;
        uint val2;
    }

    // NOTE(hbrodin): a is never written, should only become a_0. Same for astorage (astorage_0). Phi-nodes at entry
    // should only add new versions of a state variable if it is actually written.
    A[] a;
    A astorage;

    function test_array() internal {
        accept_array_entry(a[2]);
        accept_array_entry(a[3]);
        accept_array_entry(astorage);
    }

    function accept_array_entry(A storage val) internal returns (uint) {
        // val is either a[2], a[3] or astorage_0. Ideally this could be identified.
        uint five = 5;

        // NOTE(hbrodin): If the following line is enabled, there would ideally be a phi-node representing writes
        // to either a or astorage.
        //val.val2 = 4;
        b(five);
        return b(val.val1);
    }

    function b(uint value) public returns (uint){
        // Expect a phi-node at the entrypoint
        // value_1 = ϕ(value_0, five_0, REF_x), where REF_x is the reference to val.val1 in accept_array_entry.
        return value + 1;
    }
}

// test_write_through_storage_pointer_versions_aliased_state: After a write through a storage pointer, reads of the aliased state use a new version
contract WriteThroughStoragePointerVersionsAliasedState {
    struct St { uint v; }
    St s0;
    St s1;
    function f(bool c) public returns (uint) {
        St storage p = s0;
        if (c) { p = s1; }
        p.v = 10;
        return s0.v + s1.v;
    }
}

// test_storage_pointer_refers_to_through_loop
contract StoragePointerRefersToThroughLoop {
    struct St { uint v; }
    St s0;
    St s1;
    function f(uint n) public {
        St storage p = s0;
        for (uint i = 0; i < n; i++) {
            p.v = i;
            p = s1;
        }
    }
}

// test_store_merges_the_version_left_by_a_call_in_the_index: In s.arr[g()] = 1, the store updates the version of s that g() left
contract StoreMergesTheVersionLeftByACallInTheIndex {
    struct S { uint x; uint[] arr; }
    S s;
    function g() internal returns (uint) { s.x = 2; return 0; }
    function f() public returns (uint) {
        s.arr[g()] = 1;
        return s.x;
    }
}

// test_delete_through_storage_pointer_updates_the_pointed_state: delete p.arr keeps what p points to, and versions the state p points to
contract DeleteThroughStoragePointerUpdatesThePointedState {
    struct S { uint x; uint[] arr; }
    S a;
    function f(uint v) public returns (uint) {
        S storage p = a;
        delete p.arr;
        p.x = v;
        return a.x;
    }
}
