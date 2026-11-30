// Flows the data-dependency oracle (test_taint_oracle.py) observes and data dependency does
// not report.

// A call through an internal function pointer binds no callee: in the contract's context,
// the variables of double do not depend on the arguments of its callers.
contract FunctionPointer {
    uint256 public out;

    function double(uint256 x) internal pure returns (uint256) {
        return x * 2;
    }

    function apply(function(uint256) internal pure returns (uint256) f, uint256 v)
        internal
        pure
        returns (uint256)
    {
        return f(v);
    }

    function run(uint256 y) public {
        out = apply(double, y);
    }
}
