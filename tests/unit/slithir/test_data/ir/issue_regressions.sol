// solc 0.8.19
// IR of issues fixed by the overhaul, one contract per issue

// crytic/slither#2050: the member read `a.z` of a state variable shadowed by the local being
// declared is typed (uint256) and reads the state variable
struct Pair { uint256 z; }
contract ShadowedMember {
    Pair a;
    function f() external view returns (uint256) { uint256 a = a.z; return a; }
}

// crytic/slither#1851: two conditionals as call arguments are two branches, both evaluated
// before the call
contract ConditionalArguments {
    function f(uint256 x) public pure returns (uint256) { return g(x > 0 ? 1 : 2, x > 1 ? 3 : 4); }
    function g(uint256 x, uint256 y) private pure returns (uint256) { return x + y; }
}

// crytic/slither#1829: copying an array variable or a call result is an assignment, not an
// array literal
contract ArrayCopies {
    function copy(uint256[] memory arr) public pure returns (uint256) {
        uint256[] memory arr2 = arr;
        return arr2.length;
    }
    function fromCall(uint256 n) public pure returns (uint256[] memory x) {
        if (n > 0) x = fromCall(n - 1);
    }
}

// crytic/slither#1827: an array literal in a returned tuple is one uint256[2] value
contract ReturnedArrayLiteral {
    function f() public pure returns (uint256[2] memory, uint256) { return ([uint256(1), 2], 3); }
}

// crytic/slither#1822: the address and selector members of an external function variable
contract Callee {}
contract FunctionMembers {
    Callee callee;
    function(Callee, address, uint256, bytes memory) external delegated;
    function f(uint256 x, bytes calldata data) public returns (bytes memory) {
        (bool ok, bytes memory out) = delegated.address.delegatecall(
            abi.encodeWithSelector(delegated.selector, callee, msg.sender, x, data)
        );
        require(ok, string(out));
        return out;
    }
}

// crytic/slither#1798: abi.decode to a struct, into a local named like the struct
contract DecodeShadowedStruct {
    struct B { bytes f; }
    function f(bytes memory payload) external pure returns (uint256) {
        (B memory B) = abi.decode(payload, (B));
        return B.f.length;
    }
}

// crytic/slither#1797: a conditional whose condition is a conditional
contract NestedConditionalCondition {
    function f(uint256 x) public pure returns (uint256) {
        return (x != 10 ? x > 10 : x < 10) ? 1 : 2;
    }
}

// crytic/slither#1794: abi.decode to a library enum, alone and in a tuple
library EnumLib { enum E { A, B } }
contract DecodeLibraryEnum {
    function f(bytes memory data) public pure returns (uint256) {
        (EnumLib.E x) = abi.decode(data, (EnumLib.E));
        (EnumLib.E y, uint256 z) = abi.decode(data, (EnumLib.E, uint256));
        (uint256 m) = abi.decode(data, (uint256));
        return uint256(x) + uint256(y) + z + m;
    }
}

// crytic/slither#1688: `x * 50` with x uint40 is a uint40 multiplication, converted after
contract LiteralOperandType {
    function f(uint40 x) external pure returns (uint256 res) { res = x * 50; }
}

// crytic/slither#1649: assembly in two branches writes the locals of its own branch
contract AssemblyBranchLocals {
    function use(uint256 v, uint256 w) public pure returns (uint256) { return v + w; }
    function f(uint256 a, uint256 b) public pure returns (uint256) {
        if (a > 0) {
            uint256 v;
            uint256 w;
            assembly { v := add(b, 1) w := byte(0, b) }
            return use(v, w);
        } else {
            uint256 v;
            uint256 w;
            assembly { v := add(b, 2) w := byte(1, b) }
            return use(v, w);
        }
    }
}

// crytic/slither#1541: a library function attached to a fixed array, called on an array literal
library FixedArrayLib { function sum(uint8[2] memory a) internal pure returns (uint8) { return a[0] + a[1]; } }
contract AttachedToLiteral {
    using FixedArrayLib for uint8[2];
    function f() public pure returns (uint8) { return [1, 2].sum(); }
}

// crytic/slither#1537: a constant indexing a nested array literal
library NestedLiteralConstant { uint8 constant value = [[1, 2], [3, 4]][1][0]; }
contract ReadsNestedLiteralConstant {
    function f() external pure returns (uint8) { return NestedLiteralConstant.value; }
}

// crytic/slither#1467: an array length from a top-level constant expression, and a user
// defined value type in a top-level struct
type Operand is uint256;
uint256 constant OPS_LENGTH = 3;
uint256 constant DOUBLE = OPS_LENGTH * 2;
struct IntegrityState { Operand op; uint256 x; }
library LengthLib {
    function len(uint256[DOUBLE] memory a) internal pure returns (uint256) { return a.length; }
}
contract TopLevelConstantLength {
    using LengthLib for uint256[DOUBLE];
    function f(IntegrityState memory s) external pure returns (uint256) {
        uint256[DOUBLE] memory a;
        return a.len() + Operand.unwrap(s.op);
    }
}

// crytic/slither#1146: continue and break in the clauses of a try in a loop
interface ICounter { function f(uint256) external returns (uint256); }
contract TryInLoop {
    ICounter counter;
    function f(uint256 n) external returns (uint256 s) {
        for (uint256 k = 0; k < n; k++) {
            try counter.f(k) returns (uint256 v) {
                if (v == 0) continue;
                s += v;
                if (v > 10) break;
            } catch Error(string memory) {
                continue;
            } catch {
                break;
            }
        }
    }
}

// crytic/slither#2836: conditionals over struct members, in a state variable initializer and as
// a returned value
contract Holder { struct S { uint32 user; } }
contract ConditionalStructMembers {
    Holder.S a;
    Holder.S b;
    Holder[] holders = new Holder[]((true ? a.user : b.user));
    function pick(bool c) external view returns (Holder.S memory) { return c ? a : b; }
}

// crytic/slither#2810: the components of a tuple are evaluated left to right: `a` gets the
// index before the increment
contract TupleEvaluationOrder {
    uint256 public index;
    uint256 public a;
    uint256 public b;
    function f() public { (a, b) = (index, ++index); }
}

// crytic/slither#2647: a conditional choosing an internal function
contract ConditionalFunction {
    function f() public {}
    function g() public {}
    function() r = true ? g : f;
    function h(bool c) public { function() internal x = c ? g : f; x(); }
}

// crytic/slither#2644: an assignment to an element of an array literal
contract AssignedArrayLiteral {
    function f() public pure { [hex""][0] = hex"30"; }
}

// crytic/slither#2643: a nested tuple assignment without variables
contract EmptyNestedTuple {
    function g() private pure returns (int256) {
        int256 a = 3;
        ((, ), ) = ((7, 8), 9);
        return a;
    }
    function f() external pure returns (int256) { return g(); }
}

// crytic/slither#2209: overloads that differ by the length of an array argument
contract ArrayOverloads {
    function f(uint256[2] calldata arr) external {}
    function f(uint256[4] calldata arr) external {}
}
contract CallsArrayOverloads {
    function g(ArrayOverloads o, uint256 num) public {
        o.f([0, num]);
        o.f([uint256(0), num, 1, 2]);
    }
}

// crytic/slither#2202: using-for on a user defined value type constant, inside a sum
library MulDiv {
    function mulDiv(uint256 x, uint256 y, uint256 d) internal pure returns (uint256) { return x * y / d; }
}
library Narrow {
    function toUint128(uint256 value) internal pure returns (uint128) {
        require(value <= type(uint128).max);
        return uint128(value);
    }
}
type BPS is uint16;
library Percentages {
    using MulDiv for uint256;
    BPS public constant HUNDRED_PERCENT = BPS.wrap(10000);
    function percentOf(BPS bps, uint256 amount) internal pure returns (uint256) {
        return amount.mulDiv(BPS.unwrap(bps), BPS.unwrap(HUNDRED_PERCENT));
    }
}
contract UserTypeUsingFor {
    BPS private constant FULL = BPS.wrap(10000);
    using Narrow for uint256;
    using Percentages for BPS;
    function f(uint128 a) external pure returns (uint128) { return (a + FULL.percentOf(a)).toUint128(); }
}

// crytic/slither#2160: a Yul function with a for loop that updates its parameter
contract YulLoopOnParameter {
    function f(uint256 p, uint256 q, uint256 e) external pure returns (uint256 l) {
        assembly {
            function cmp(p_, q_, e_) -> _l {
                for { e_ := sub(e_, q_) } lt(_l, e_) { _l := add(_l, 1) } {
                    e_ := mul(iszero(byte(0, xor(mload(add(p_, _l)), mload(add(q_, _l))))), e_)
                }
            }
            l := cmp(p, q, e)
        }
    }
}

// crytic/slither#2100: Yul functions named alike in the assembly of two overloads are distinct
contract YulFunctionsOfOverloads {
    function f(bytes32 p0) internal pure returns (uint256 r) {
        assembly {
            function g(w) -> v { v := w }
            r := g(p0)
        }
    }
    function f(bytes32 p0, bytes32 p1) internal pure returns (uint256 r) {
        assembly {
            function g(w, x) -> v { v := add(w, x) }
            r := g(p0, p1)
        }
    }
    function run() external pure returns (uint256) { return f(0) + f(0, 0); }
}
