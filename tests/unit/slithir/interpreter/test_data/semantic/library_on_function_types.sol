// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic tests
// libraries/internal_library_function_attached_to_{internal,external}_function_type*.sol:
// `using L for function(...)` attaches to the function type with these parameters, return values
// and visibility, also a library function named like the `selector` member
library L {
    function double(function(uint) internal pure returns (uint) f, uint x) internal pure returns (uint) {
        return f(x) * 2;
    }

    function selector(function(uint) internal pure returns (uint) f, uint x) internal pure returns (uint) {
        return f(x) + 1;
    }

    function triple(function(uint) external pure returns (uint) f, uint x) internal pure returns (uint) {
        return f(x) * 3;
    }
}

contract C {
    using L for function(uint) internal pure returns (uint);
    using {L.triple} for function(uint) external pure returns (uint);

    function identity(uint x) internal pure returns (uint) {
        return x;
    }

    function external_identity(uint x) external pure returns (uint) {
        return x;
    }

    function internalType(uint value) public pure returns (uint) {
        return identity.double(value);
    }

    function namedSelector(uint value) public pure returns (uint) {
        return identity.selector(value);
    }

    function externalType(uint value) public view returns (uint) {
        return this.external_identity.triple(value);
    }
}
// ----
// internalType(uint256): 5 -> 10
// namedSelector(uint256): 5 -> 6
// externalType(uint256): 5 -> 15
