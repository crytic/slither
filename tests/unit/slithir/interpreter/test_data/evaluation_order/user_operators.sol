// User-defined operators (solc >= 0.8.19) and modifier arguments
pragma solidity >=0.8.19;

type Amount is uint256;

function add(Amount a, Amount b) pure returns (Amount) {
    return Amount.wrap(Amount.unwrap(a) + Amount.unwrap(b));
}

using {add as +} for Amount global;

contract UserOperators {
    uint t;

    function v(uint id) internal returns (uint) {
        t = t * 10 + id;
        return id;
    }

    function a(uint id) internal returns (Amount) {
        return Amount.wrap(v(id));
    }

    modifier pair(uint x, uint y) {
        _;
    }

    function userOperator() public returns (uint) {
        t = 0;
        a(1) + a(2);
        return t;
    }

    function modifierArgs() public pair(v(1), v(2)) returns (uint) {
        uint r = t;
        t = 0;
        return r;
    }

    function modifierArgOperands() public pair(v(1) + v(2), v(3)) returns (uint) {
        uint r = t;
        t = 0;
        return r;
    }
}
