// test_basic_operations_ssa: Snapshot test for basic arithmetic and control flow SSA
contract BasicOperationsSsa {
    uint256 public stateVar;

    function arithmetic(uint a, uint b) external pure returns (uint) {
        uint sum = a + b;
        uint diff = a - b;
        uint prod = a * b;
        return sum + diff + prod;
    }

    function conditional(uint x) external pure returns (uint) {
        if (x > 10) {
            return x * 2;
        } else {
            return x + 1;
        }
    }

    function loop(uint n) external pure returns (uint) {
        uint sum = 0;
        for (uint i = 0; i < n; i++) {
            sum += i;
        }
        return sum;
    }

    function stateAccess(uint val) external {
        stateVar = val;
        uint local = stateVar + 1;
        stateVar = local;
    }
}

// test_calls_ssa: Snapshot test for function calls SSA
interface CallsSsaITarget {
    function externalFunc(uint) external returns (uint);
}

contract CallsSsaCalls {
    function internalCallTest(uint x) external pure returns (uint) {
        return _helper(x) + _helper(x * 2);
    }

    function _helper(uint val) internal pure returns (uint) {
        return val * 3;
    }

    function externalCallTest(address target, uint x) external returns (uint) {
        return CallsSsaITarget(target).externalFunc(x);
    }

    function solidityCallTest(bytes memory data) external pure returns (bytes32) {
        return keccak256(data);
    }
}

// test_complex_types_ssa: Snapshot test for complex types (arrays, structs, tuples) SSA
contract ComplexTypesSsa {
    uint[] public dynamicArray;
    mapping(uint => uint) public myMapping;

    struct Point {
        uint x;
        uint y;
    }

    function arrayOps() external returns (uint) {
        dynamicArray.push(1);
        dynamicArray.push(2);
        uint len = dynamicArray.length;
        uint first = dynamicArray[0];
        delete dynamicArray;
        return len + first;
    }

    function structOps() external pure returns (uint) {
        Point memory p = Point(10, 20);
        return p.x + p.y;
    }

    function tupleOps() external pure returns (uint, uint) {
        (uint a, uint b) = _returnTuple();
        return (a + 1, b + 1);
    }

    function _returnTuple() internal pure returns (uint, uint) {
        return (42, 24);
    }
}
