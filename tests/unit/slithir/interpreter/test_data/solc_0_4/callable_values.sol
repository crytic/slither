// SPDX-License-Identifier: AGPL-3.0
pragma solidity ^0.4.26;

// solc < 0.5 stores events and contract creation functions in `var` locals. Such a value is
// nothing at runtime but the wei that `.value(v)` binds: solc takes the callee from the type of
// the variable, which `var` infers from its initializer (functioncall-0.4.0.sol and emit-0.4.8.sol
// of the parsing tests).
contract Child {
    uint256 public paid;

    function Child() public payable {
        paid = msg.value;
    }
}

contract CallableValues {
    event E(uint256 v);
    event F(uint256 v);

    function emitThroughVariable(uint256 a) public {
        var x = E;
        x(a);
        var y = x;
        // Still emits E: assigning a value of the same type does not change the callee
        x = F;
        y(a / 2);
        x(a / 3);
    }

    function create() public returns (uint256) {
        var deployer = new Child;
        deployer();
        Child c = deployer();
        return c.paid();
    }

    function createWithValue() public payable returns (uint256, uint256) {
        var deployer = (new Child).value(msg.value / 2);
        var other = deployer;
        deployer = (new Child).value(msg.value / 4);
        Child c = deployer();
        Child d = other();
        return (c.paid(), d.paid());
    }
}
