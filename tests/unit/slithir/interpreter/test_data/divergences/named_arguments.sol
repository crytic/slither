// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Named arguments stayed in call order when the target of the call was resolved after they were
// attached (library calls, `using for` calls, `Base.f`), and for events and custom errors (solc
// semantic tests libraries/*_named_parameters.sol, errors/*_named_parameters*.sol,
// events/event_emit_with_named_parameters.sol, inheritance/inherited_function_named_parameters.sol)
library L {
    function f(uint256 a, uint256 b, uint256 c) internal pure returns (uint256) {
        return 1 * a + 2 * b + 3 * c;
    }
}

contract Base {
    function h(uint256 a, uint256 b) internal virtual returns (uint256) {
        return 2 * a + b;
    }
}

contract NamedArguments is Base {
    using L for uint256;

    event E(uint256 a, bytes b);
    error Err(uint256 a, string s);

    function h(uint256 b, uint256 a) internal pure override returns (uint256) {
        return 5 * b + a;
    }

    function calls(uint8 x) external returns (uint256, uint256, uint256, uint256) {
        return (L.f({c: 3, a: x, b: 2}), L.f({c: x, a: 1, b: 2}), uint256(x).f({c: 4, b: 5}), Base.h({b: x, a: 7}));
    }

    function emits(uint256 x) external {
        emit E({b: "event", a: x});
    }

    function reverts(uint256 x) external pure {
        if (x % 2 == 0) revert Err({s: "even", a: x});
    }
}
