// Field-sensitive dependency through memory structs, storage pointers and mappings.

contract Fields {
    struct S { uint x; uint y; }
    S s;
    uint c;
    uint d;
    mapping(uint => S) m;

    function set(S storage p, uint v) internal { p.x = v; }

    function memoryFields(uint pa, uint pb) public {
        S memory loc;
        loc.x = pa;
        loc.y = pb;
        c = loc.y; //~ depends(contract): c <- pb
        //~| !depends(contract): c <- pa
    }

    // The write through the storage pointer reaches s.x, not s.y
    function storageFields(uint qa) public {
        set(s, qa); //~ depends(contract): s <- qa
        d = s.y; //~ !depends(contract): d <- qa
    }

    function mappingFields(uint k, uint ma, uint mb) public {
        m[k].x = ma; //~ depends(contract): m <- ma
        m[k].y = mb;
    }

    function readMapping(uint k) public view returns (uint r) {
        r = m[k].y; //~ depends(contract): r <- mappingFields.mb
        //~| !depends(contract): r <- mappingFields.ma
    }
}

contract StorageCalls {
    struct S { uint x; uint y; }
    S st;

    function set(S storage p, uint v) internal { p.x = v; }

    // Calls in branches keep every stored value
    function branches(bool c, uint a, uint b) public {
        if (c) { set(st, a); } else { set(st, b); }
        //~^ depends: st <- a, b
    }

    // A call through a storage pointer writes the state variable
    function pointer(bool c, uint a, uint b) public {
        S storage p = st;
        if (c) { set(p, a); } else { set(p, b); }
        //~^ depends: p <- a, b
        //~| depends: st <- a, b
    }
}

contract ReturnedPointer {
    struct S { uint x; uint y; }
    S st;
    uint out;

    function get() internal view returns (S storage) { return st; }

    // A store through a returned storage pointer, directly or through a local
    function viaTemporary(uint a) public { get().x = a; } //~ depends(contract): st <- a
    function viaLocal(uint b) public { S storage p = get(); p.x = b; } //~ depends(contract): st <- b
    function reader() public { out = st.x; } //~ depends(contract): out <- viaTemporary.a, viaLocal.b
}
