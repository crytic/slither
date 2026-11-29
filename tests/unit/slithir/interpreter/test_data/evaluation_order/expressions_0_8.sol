// Evaluation order probes for solc >= 0.8.12 (see expressions.sol for the conventions).
pragma solidity >=0.8.12;

contract Made {
    uint public a;

    constructor(uint x) payable {
        a = x;
    }
}

function plusFree(uint a, uint b) pure returns (uint) {
    return a + b;
}

contract Expressions08 {
    using {plusFree} for uint;

    error Two(uint a, uint b);

    uint[][] lists;

    uint t;

    function v(uint id) internal returns (uint) {
        t = t * 10 + id;
        return id;
    }

    function k(uint id) internal returns (uint) {
        t = t * 10 + id;
        return t;
    }

    function ext(uint a, uint b) public payable returns (uint) {
        return a * 10 + b;
    }

    function errorArgs() public {
        t = 0;
        revert Two(k(1), k(2));
    }

    function encodeSelectorArgs() public returns (uint) {
        t = 0;
        abi.encodeWithSelector(bytes4(uint32(v(1))), v(2));
        return t;
    }

    function bytesConcatArgs() public returns (uint) {
        t = 0;
        bytes.concat(bytes32(v(1)), bytes32(v(2)));
        return t;
    }

    function callOptions() public payable returns (uint) {
        t = 0;
        this.ext{value: v(1) - 1, gas: v(2) * 100000}(v(3), v(4));
        return t;
    }

    function newOptions() public payable returns (uint) {
        t = 0;
        new Made{value: v(1) - 1}(v(2));
        return t;
    }

    function uncheckedOperands() public returns (uint) {
        t = 0;
        unchecked {
            v(1) - v(2);
        }
        return t;
    }

    function signedShift() public returns (uint) {
        t = 0;
        int256(v(1)) >> v(2);
        return t;
    }

    function lowLevelCall() public returns (uint) {
        t = 0;
        address(this).call(abi.encodeWithSignature("ext(uint256,uint256)", v(1), v(2)));
        return t;
    }

    function tryCallArgs() public returns (uint) {
        t = 0;
        try this.ext(v(1), v(2)) returns (uint) {} catch {}
        return t;
    }

    function attachedFreeArgs() public returns (uint) {
        t = 0;
        v(1).plusFree(v(2));
        return t;
    }

    function pushAssign() public returns (uint) {
        t = 0;
        while (lists.length < 3) lists.push();
        lists[v(1)].push() = v(2);
        return t;
    }

    function stringConcatArgs() public returns (uint) {
        t = 0;
        string.concat(string(abi.encode(v(1))), string(abi.encode(v(2))));
        return t;
    }

    function requireErrorArgs() public {
        t = 0;
        require(v(1) == 0, string(abi.encode(k(2), k(3))));
    }

    function self(uint id) internal returns (Expressions08) {
        v(id);
        return this;
    }

    function gasFirstOptions() public payable returns (uint) {
        t = 0;
        this.ext{gas: v(1) * 100000, value: v(2) - 1}(v(3), v(4));
        return t;
    }

    function targetOptions() public payable returns (uint) {
        t = 0;
        self(1).ext{value: v(2) - 1}(v(3), v(4));
        return t;
    }
}
