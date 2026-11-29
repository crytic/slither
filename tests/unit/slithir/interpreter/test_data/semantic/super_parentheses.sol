// SPDX-License-Identifier: GPL-3.0
// From solc's semantic test various/super_parentheses.sol: `(super).f` is `super.f`, resolved in
// the linearization of the most derived contract
contract A {
    function f() public virtual returns (uint256 r) {
        return 1;
    }
}


contract B is A {
    function f() public virtual override returns (uint256 r) {
        return ((super).f)() | 2;
    }
}


contract C is A {
    function f() public virtual override returns (uint256 r) {
        return ((super).f)() | 4;
    }
}


contract D is B, C {
    function f() public override(B, C) returns (uint256 r) {
        return ((super).f)() | 8;
    }
}
// ----
// f() -> 15
