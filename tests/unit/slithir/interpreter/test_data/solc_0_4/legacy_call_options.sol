pragma solidity >=0.4.24 <0.7.0;

// Before 0.7, `f.value(v)` and `f.gas(g)` set the options of a call. A function named value or
// gas is a call like any other (crytic/slither#1923, #2046): it was taken for an option.
interface IOptions {
    function value(uint256 z) external returns (uint256);

    function gas(uint256 z) external returns (uint256);
}

library Lib {
    function value(uint256 a, uint256 b) internal pure returns (uint256) {
        return a * 3 + b;
    }
}

contract Child {
    uint256 public got;

    constructor() public payable {
        got = msg.value;
    }
}

contract LegacyCallOptions {
    using Lib for uint256;

    uint256 public counter;

    function value(uint256 z) external returns (uint256) {
        counter += z;
        return z * 2;
    }

    function gas(uint256 z) external returns (uint256) {
        counter += 1;
        return z + 1;
    }

    function paid() external payable returns (uint256) {
        return msg.value;
    }

    function callNamedValue(uint8 z) external returns (uint256) {
        return IOptions(address(this)).value(z) + IOptions(address(this)).gas(z);
    }

    function libraryNamedValue(uint8 z) external pure returns (uint256) {
        uint256 a = z;
        return Lib.value(a, 1) + a.value(2);
    }

    function valueThenGas(uint8 v) external payable returns (uint256) {
        return this.paid.value(v % 2).gas(50000)();
    }

    function gasThenValue(uint8 v) external payable returns (uint256) {
        return this.paid.gas(50000).value(v % 2)();
    }

    function create(uint8 v) external payable returns (uint256) {
        Child c = (new Child).value(v % 2)();
        return c.got();
    }
}
