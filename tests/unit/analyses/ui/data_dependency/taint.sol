// is_tainted: taint from public parameters, and from msg.* and tx.* unless only inputs count.

contract Owner {
    address owner;

    function claim() public {
        owner = msg.sender; //~ tainted(contract): owner
        //~| !tainted(contract, inputs): owner
    }
}

contract Sources {
    uint256 fromParam;
    uint256 fromValue;
    uint256 fromTime;
    uint256 fromConstant;
    uint256 fromOrigin;
    uint256 count;

    // crytic/slither#404: constructor arguments are inputs too
    constructor(uint256 initial) {
        count = initial; //~ tainted(contract, inputs): count
    }

    function deposit(uint256 amount) external payable {
        fromParam = amount; //~ tainted(contract, inputs): fromParam
        fromValue = msg.value; //~ tainted(contract): fromValue
        //~| !tainted(contract, inputs): fromValue
        fromOrigin = uint256(uint160(tx.origin)); //~ tainted(contract): fromOrigin
    }

    // block.timestamp is not attacker controlled
    function tick() external {
        fromTime = block.timestamp; //~ !tainted(contract): fromTime
        fromConstant = 7; //~ !tainted(contract): fromConstant
    }

    // An internal function's parameter is tainted through its callers
    function _store(uint256 v) internal returns (uint256 kept) {
        kept = v; //~ tainted(function, inputs): kept
    }

    function store(uint256 w) external {
        _store(w);
    }

    // Only parameters of public and external functions are inputs
    function _unused(uint256 z) internal pure returns (uint256 k) {
        k = z; //~ !tainted(function, inputs): k
    }
}
