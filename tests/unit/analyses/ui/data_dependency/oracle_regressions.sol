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
