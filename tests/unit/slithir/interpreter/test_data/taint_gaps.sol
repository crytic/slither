// Flows the data-dependency oracle (test_taint_oracle.py) observes and data dependency did
// not report.

// A call through an internal function pointer bound no callee: in the contract's context,
// the variables of double did not depend on the arguments of its callers.
contract FunctionPointer {
    uint256 public out;

    function double(uint256 x) internal pure returns (uint256) {
        return x * 2;
    }

    function applyTo(function(uint256) internal pure returns (uint256) f, uint256 v)
        internal
        pure
        returns (uint256)
    {
        return f(v);
    }

    function run(uint256 y) public {
        out = applyTo(double, y);
    }
}

// User-defined value types: an operator and an attached library function. In the library's
// context, less's variables missed what the contract's functions stored in the storage they
// read (solc semanticTests userDefinedValueType/erc20)
type U is uint256;

function sub(U a, U b) pure returns (U) {
    return U.wrap(U.unwrap(a) - U.unwrap(b));
}

using {sub as -} for U global;

library FixedMath {
    function less(U a, U b) internal pure returns (U) {
        return U.wrap(U.unwrap(a) - U.unwrap(b));
    }
}

contract Operators {
    using FixedMath for U;

    U public total = U.wrap(1000);

    function decrease(uint256 x) public {
        total = total - U.wrap(x % 100);
    }

    function lessen(uint256 x) public {
        total = total.less(U.wrap(x % 100));
    }
}
