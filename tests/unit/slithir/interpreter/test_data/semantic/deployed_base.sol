// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// storageLayoutSpecifier/inheritance_from_same_base_state_var_slots.sol: a contract that another
// contract inherits from is deployed too, with its own storage layout
contract A {
    uint public x;

    function set(uint v) public {
        x = v;
    }
}

contract B is A layout at 5 {
    uint public y;
}

contract Test {
    A a = new A();
    B b = new B();

    function f() public returns (uint, uint) {
        a.set(3);
        b.set(4);
        return (a.x(), b.x());
    }
}
// ----
// f() -> 3, 4
