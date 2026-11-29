// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// immutable/delete.sol: `delete` of an immutable in the constructor resets its value, it is not
// in storage
contract C {
    uint8 public immutable a = 0x42;
    uint public c;

    constructor() {
        delete a;
        c = a + 1;
    }
}
// ----
// a() -> 0
// c() -> 1
