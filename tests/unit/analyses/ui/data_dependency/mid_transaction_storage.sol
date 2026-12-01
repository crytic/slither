// A function called internally reads what its caller wrote to storage before the call, even
// when the caller overwrites it afterwards (taint oracle, generated program seed 118).

contract MidTransaction {
    uint256 trace;

    function hb(uint8 a) internal returns (bool) {
        uint256 t = trace * 11; //~ depends(contract): t <- f1.x
        trace = t + a;
        return a % 2 == 0;
    }

    function f1(uint256 x) public {
        trace += x;
        hb(10);
        trace = 10;
    }

    // Not called by f1: it only sees what transactions leave in storage
    function other() public view returns (uint256 o) {
        o = trace; //~ !depends(contract): o <- f1.x
    }
}

// Through a chain of internal calls
contract Chain {
    uint256 s;

    function leaf() internal view returns (uint256 l) {
        l = s; //~ depends(contract): l <- outer.x
    }

    function middle() internal view returns (uint256) {
        return leaf();
    }

    function outer(uint256 x) public {
        s = x;
        middle();
        s = 0;
    }
}
