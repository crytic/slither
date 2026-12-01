// Calls of external (linked) library functions: probe only, the differential harness skips
// contracts that need linking.
library ExtLib {
    function plus(uint a, uint b) public pure returns (uint) {
        return a + b;
    }
}

contract Libraries {
    using ExtLib for uint;

    uint t;

    function v(uint id) internal returns (uint) {
        t = t * 10 + id;
        return id;
    }

    function boundExternal() public returns (uint) {
        t = 0;
        v(1).plus(v(2));
        return t;
    }

    function directExternal() public returns (uint) {
        t = 0;
        ExtLib.plus(v(1), v(2));
        return t;
    }
}
