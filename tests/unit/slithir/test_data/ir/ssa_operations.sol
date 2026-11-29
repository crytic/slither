// test_ssa_single_definition: Each SSA variable should be defined exactly once
contract SsaSingleDefinition {
    function multiAssign(uint x) external pure returns (uint) {
        uint a = x;
        a = a + 1;
        a = a * 2;
        a = a - 3;
        return a;
    }
}

// test_ssa_read_before_write: SSA reads should reference previously defined versions
contract SsaReadBeforeWrite {
    function chainedOps(uint x) external pure returns (uint) {
        uint a = x + 1;
        uint b = a + 2;
        uint c = b + 3;
        return a + b + c;
    }
}

// test_ssa_phi_rvalue_count: Phi nodes should have correct number of rvalues (matching predecessors)
contract SsaPhiRvalueCount {
    function threeWayBranch(uint x) external pure returns (uint) {
        uint result;
        if (x == 1) {
            result = 10;
        } else if (x == 2) {
            result = 20;
        } else {
            result = 30;
        }
        return result;
    }
}

// test_binary_operation_type_preserved: Binary operations should preserve their operation type after SSA copy
contract BinaryOperationTypePreserved {
    function arithmetic(uint a, uint b) external pure returns (uint, uint, uint, uint) {
        return (a + b, a - b, a * b, a / b);
    }
}

// test_high_level_call_attributes_preserved: HighLevelCall should preserve function reference and call metadata
interface HighLevelCallAttributesPreservedITarget {
    function doSomething(uint x) external returns (uint);
}
contract HighLevelCallAttributesPreservedTest {
    function callExternal(address target, uint x) external returns (uint) {
        return HighLevelCallAttributesPreservedITarget(target).doSomething(x);
    }
}

// test_internal_call_function_preserved: InternalCall should preserve the function reference
contract InternalCallFunctionPreserved {
    function helper(uint x) internal pure returns (uint) {
        return x * 2;
    }
    function main(uint x) external pure returns (uint) {
        return helper(x) + helper(x + 1);
    }
}

// test_library_call_stays_library_call: LibraryCall should not be demoted to HighLevelCall after copy
library LibraryCallStaysLibraryCallMathLib {
    function double(uint x) external pure returns (uint) {
        return x * 2;
    }
}
contract LibraryCallStaysLibraryCallTest {
    using LibraryCallStaysLibraryCallMathLib for uint;
    function useLib(uint x) external pure returns (uint) {
        return x.double();
    }
}

// test_event_call_name_preserved: EventCall should preserve the event name
contract EventCallNamePreserved {
    event Transfer(address indexed from, address indexed to, uint value);
    function emitEvent(address to, uint amount) external {
        emit Transfer(msg.sender, to, amount);
    }
}

// test_solidity_call_function_preserved: SolidityCall should preserve the built-in function reference
contract SolidityCallFunctionPreserved {
    function hashData(bytes memory data) external pure returns (bytes32) {
        return keccak256(data);
    }
}

// test_new_contract_contract_preserved: NewContract should preserve the contract being created
contract NewContractContractPreservedChild {
    uint public value;
    constructor(uint v) { value = v; }
}
contract NewContractContractPreservedTest {
    function create(uint v) external returns (address) {
        NewContractContractPreservedChild c = new NewContractContractPreservedChild(v);
        return address(c);
    }
}

// IR_COVERAGE_CONTRACT of test_copy_ir.py: every IR operation

library MathLib {
    function add(uint a, uint b) external pure returns (uint) {
        return a + b;
    }
}

interface IExternal {
    function externalCall(uint) external returns (uint);
}

contract Target {
    function targetFunc() external pure returns (uint) { return 42; }
}

contract IRCoverage {
    using MathLib for uint;

    // State variables for various operations
    uint public stateVar;
    uint[] public dynamicArray;
    mapping(uint => uint) public myMapping;

    struct MyStruct {
        uint x;
        uint y;
    }

    event MyEvent(uint indexed value);

    // Assignment, Binary, Condition, Return
    function testAssignmentBinaryCondition(uint a, uint b) external pure returns (uint) {
        uint result = a;              // Assignment
        result = a + b;               // Binary (addition)
        result = a * b;               // Binary (multiplication)
        result = a - b;               // Binary (subtraction)
        result = a / (b > 0 ? b : 1); // Binary (division) + Condition
        if (result > 10) {            // Condition
            result = 10;
        }
        return result;                // Return
    }

    // Unary operations
    function testUnary(uint a) external pure returns (uint) {
        return ~a;  // Unary bitwise not
    }

    // TypeConversion
    function testTypeConversion(uint256 a) external pure returns (uint128) {
        return uint128(a);  // TypeConversion
    }

    // Index, Length, Member
    function testIndexLengthMember() external view returns (uint) {
        uint len = dynamicArray.length;     // Length
        if (len > 0) {
            return dynamicArray[0];         // Index
        }
        return 0;
    }

    // NewArray, InitArray
    function testNewArray() external pure returns (uint[] memory) {
        uint[] memory arr = new uint[](3);  // NewArray
        arr[0] = 1;
        arr[1] = 2;
        arr[2] = 3;
        return arr;
    }

    function testInitArray() external pure returns (uint[3] memory) {
        uint[3] memory arr = [uint(1), 2, 3];  // InitArray
        return arr;
    }

    // NewStructure
    function testNewStructure() external pure returns (uint) {
        MyStruct memory s = MyStruct(10, 20);  // NewStructure
        return s.x + s.y;
    }

    // InternalCall
    function testInternalCall(uint a) external pure returns (uint) {
        return _helper(a);  // InternalCall
    }

    function _helper(uint x) internal pure returns (uint) {
        return x * 2;
    }

    // EventCall
    function testEventCall(uint value) external {
        emit MyEvent(value);  // EventCall
    }

    // HighLevelCall
    function testHighLevelCall(address target) external returns (uint) {
        return Target(target).targetFunc();  // HighLevelCall
    }

    // LibraryCall
    function testLibraryCall(uint a, uint b) external pure returns (uint) {
        return a.add(b);  // LibraryCall
    }

    // LowLevelCall
    function testLowLevelCall(address target) external returns (bool, bytes memory) {
        return target.call("");  // LowLevelCall
    }

    // Transfer, Send
    function testTransferSend(address payable recipient) external {
        recipient.transfer(1 wei);  // Transfer
    }

    function testSend(address payable recipient) external returns (bool) {
        return recipient.send(1 wei);  // Send
    }

    // Delete
    function testDelete() external {
        delete stateVar;  // Delete
    }

    // NewContract
    function testNewContract() external returns (address) {
        Target t = new Target();  // NewContract
        return address(t);
    }

    // SolidityCall (built-in functions)
    function testSolidityCall() external view returns (bytes32) {
        return keccak256(abi.encodePacked(block.timestamp));  // SolidityCall
    }

    // Unpack (from tuple return)
    function testUnpack() external pure returns (uint, uint) {
        (uint a, uint b) = _returnTuple();  // Unpack
        return (a, b);
    }

    function _returnTuple() internal pure returns (uint, uint) {
        return (1, 2);
    }

    // InternalDynamicCall (function pointer)
    function testInternalDynamicCall(uint a) external pure returns (uint) {
        function(uint) pure returns(uint) f = _helper;
        return f(a);  // InternalDynamicCall
    }

    // NewElementaryType
    function testNewElementaryType() external pure returns (bytes memory) {
        return new bytes(32);  // NewElementaryType
    }

    // CodeSize (address.code.length)
    function testCodeSize(address target) external view returns (uint) {
        return target.code.length;  // CodeSize
    }

    // Nop - generated in some edge cases, hard to trigger directly
}

// PHI_TEST_CONTRACT of test_copy_ir.py

contract PhiTests {
    // Simple if-else creates phi node
    function simpleIfElse(uint x) external pure returns (uint) {
        uint result;
        if (x > 10) {
            result = 1;
        } else {
            result = 2;
        }
        return result;  // result needs phi node here
    }

    // Loop creates phi node
    function simpleLoop(uint n) external pure returns (uint) {
        uint sum = 0;
        for (uint i = 0; i < n; i++) {
            sum += i;  // sum and i need phi nodes at loop header
        }
        return sum;
    }

    // Nested control flow
    function nestedControl(uint x, uint y) external pure returns (uint) {
        uint result = 0;
        if (x > 0) {
            if (y > 0) {
                result = x + y;
            } else {
                result = x;
            }
        } else {
            result = y;
        }
        return result;
    }
}
