// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: a parenthesized `(super).g` is `super.g`,
// dispatched along the linearization of the most derived contract (Diamond, Right, Left, Root)
contract Root {
    function g() public virtual returns (uint256) {
        return 100;
    }
}

contract Left is Root {
    function g() public virtual override returns (uint256) {
        return (super).g() + 20;
    }
}

contract Right is Root {
    function g() public virtual override returns (uint256) {
        return ((super).g)() + 3;
    }
}

contract Diamond is Left, Right {
    function g() public override(Left, Right) returns (uint256) {
        return ((super).g)() * 2;
    }

    function plain() public returns (uint256) {
        return super.g();
    }
}
// ----
// g() -> 246
// plain() -> 123
