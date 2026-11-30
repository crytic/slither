// An array's length, the fields of a pushed struct literal and a deleted element are
// locations of their own: what is stored elsewhere does not flow into them
// (crytic/slither#1436, #2712).

contract Lengths {
    struct P { uint t; uint n; }
    uint[] times;
    P[] ps;
    mapping(uint => P) byId;

    function addTime() external { times.push(block.timestamp); }

    function addP() external { ps.push(P(block.timestamp, 0)); }

    function setDeadline(uint id) external { byId[id].t = block.timestamp; }

    function clear(uint id) external { delete byId[id]; }

    function lenTimes() external view returns (uint l) {
        l = times.length; //~ !depends(contract): l <- block.timestamp
    }

    function lenPs() external view returns (uint l) {
        l = ps.length; //~ !depends(contract): l <- block.timestamp
    }

    function element(uint i) external view returns (uint e) {
        e = times[i]; //~ depends(contract): e <- block.timestamp
    }

    function literalOtherField(uint i) external view returns (uint n) {
        n = ps[i].n; //~ !depends(contract): n <- block.timestamp
    }

    function literalField(uint i) external view returns (uint t) {
        t = ps[i].t; //~ depends(contract): t <- block.timestamp
    }

    function afterDelete(uint id) external view returns (uint n) {
        n = byId[id].n; //~ !depends(contract): n <- block.timestamp
    }

    function deletedField(uint id) external view returns (uint t) {
        t = byId[id].t; //~ depends(contract): t <- block.timestamp
    }
}

// A struct built field by field in memory, then stored, keeps its fields apart
contract MemoryCopy {
    struct P { uint t; uint n; }
    P stored;

    function save(uint n) external {
        P memory p;
        p.t = block.timestamp;
        p.n = n;
        stored = p;
    }

    function readN() external view returns (uint n) {
        n = stored.n; //~ !depends(contract): n <- block.timestamp
        //~| depends(contract): n <- save.n
    }
}

// Destructuring a call's results stores into storage fields and state variables
contract Destructuring {
    struct D { uint packed; uint other; }
    mapping(uint => D) delays;
    uint latest;

    function update() internal view returns (uint, uint) {
        return (block.timestamp + 1, 2);
    }

    function setField(uint id) external {
        uint second;
        (delays[id].packed, second) = update();
    }

    function setState() external {
        uint second;
        (latest, second) = update();
    }

    function readField(uint id) external view returns (uint p) {
        p = delays[id].packed; //~ depends(contract): p <- block.timestamp
    }

    function readState() external view returns (uint l) {
        l = latest; //~ depends(contract): l <- block.timestamp
    }
}
