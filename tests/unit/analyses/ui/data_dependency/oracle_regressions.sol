// Found by the data-dependency oracle (slither/slithir/interpreter/difffuzz/taint_oracle.py).

contract FieldChain {
    struct Rec { uint256 a; bytes16 m2; }
    mapping(uint8 => Rec) recs;

    // A field read depends on the state variable it is reached through, not on the other
    // fields of the element
    function field(uint256 p) external returns (bytes16) {
        recs[0].a = p;
        bytes16 v = recs[0].m2;
        return v; //~ depends(function): v <- recs
        //~| !depends(function): v <- p
    }
}

// Copying through a storage pointer reads the state variable it points to
contract PointerCopy {
    struct S { uint256 a; uint16[] b; }
    S s;
    mapping(uint256 => S) m;

    function copy() public {
        S storage p = s;
        m[1] = p; //~ depends(function): m <- s
    }
}
