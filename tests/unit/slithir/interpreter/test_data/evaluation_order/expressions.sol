// Evaluation order probes that compile with solc 0.4.24 to 0.8.x.
//
// Each probe resets `t`, evaluates one construct whose operands are marked with v(id) (which
// appends id to `t` and returns id) or k(id) (which appends id and returns the new `t`), and
// returns `t`: 12 means left to right, 21 right to left. The legacy code generator and the
// via-IR pipeline disagree on some of them; SlithIR follows the pipeline of the compilation unit.
library Lib {
    function plus(uint a, uint b) internal pure returns (uint) {
        return a + b;
    }

    function first(Expressions.S storage s, uint b) internal view returns (uint) {
        return s.a + b;
    }
}

contract Made {
    uint public a;
    uint public b;

    constructor(uint x, uint y) public {
        a = x;
        b = y;
    }
}

contract Expressions {
    using Lib for uint;
    using Lib for S;

    struct S {
        uint a;
        uint b;
    }

    event Two(uint a, uint b);
    event TwoIndexed(uint indexed a, uint indexed b);
    event Mixed(uint indexed a, uint b, uint indexed c, uint d);

    uint t;
    uint q;
    Expressions target;
    uint[5] fa;
    uint[5][5] ga;
    S[5] sa;
    uint[][3] arrs;
    mapping(uint => uint) m;
    mapping(uint => mapping(uint => uint)) mm;

    function v(uint id) internal returns (uint) {
        t = t * 10 + id;
        return id;
    }

    function k(uint id) internal returns (uint) {
        t = t * 10 + id;
        return t;
    }

    function two(uint a, uint b) internal pure returns (uint) {
        return a * 10 + b;
    }

    function ext(uint a, uint b) public pure returns (uint) {
        return a * 10 + b;
    }

    function self(uint id) internal returns (Expressions) {
        v(id);
        return this;
    }

    function pointer(uint id) internal returns (function(uint) internal returns (uint)) {
        v(id);
        return v;
    }

    function memoryArray(uint id) internal returns (uint[] memory r) {
        v(id);
        r = new uint[](5);
    }

    function setQ() internal returns (uint) {
        q = 10;
        t = t * 10 + 1;
        return 1;
    }

    // Binary operators

    function add() public returns (uint) {
        t = 0;
        v(1) + v(2);
        return t;
    }

    function sub() public returns (uint) {
        t = 0;
        v(2) - v(1);
        return t * 10;
    }

    function mul() public returns (uint) {
        t = 0;
        v(1) * v(2);
        return t;
    }

    function div() public returns (uint) {
        t = 0;
        v(1) / v(2);
        return t;
    }

    function mod() public returns (uint) {
        t = 0;
        v(1) % v(2);
        return t;
    }

    function exp() public returns (uint) {
        t = 0;
        v(1) ** v(2);
        return t;
    }

    function bitAnd() public returns (uint) {
        t = 0;
        v(1) & v(2);
        return t;
    }

    function bitOr() public returns (uint) {
        t = 0;
        v(1) | v(2);
        return t;
    }

    function bitXor() public returns (uint) {
        t = 0;
        v(1) ^ v(2);
        return t;
    }

    function shl() public returns (uint) {
        t = 0;
        v(1) << v(2);
        return t;
    }

    function shr() public returns (uint) {
        t = 0;
        v(1) >> v(2);
        return t;
    }

    function lt() public returns (uint) {
        t = 0;
        v(1) < v(2);
        return t;
    }

    function le() public returns (uint) {
        t = 0;
        v(1) <= v(2);
        return t;
    }

    function gt() public returns (uint) {
        t = 0;
        v(1) > v(2);
        return t;
    }

    function ge() public returns (uint) {
        t = 0;
        v(1) >= v(2);
        return t;
    }

    function eq() public returns (uint) {
        t = 0;
        v(1) == v(2);
        return t;
    }

    function ne() public returns (uint) {
        t = 0;
        v(1) != v(2);
        return t;
    }

    function logicalAnd() public returns (uint) {
        t = 0;
        v(1) > 0 && v(2) > 0;
        return t;
    }

    function nested() public returns (uint) {
        t = 0;
        v(1) + v(2) * v(3);
        return t;
    }

    function nestedGroups() public returns (uint) {
        t = 0;
        (v(1) + v(2)) * (v(3) + v(4));
        return t;
    }

    function sideOperandValue() public returns (uint) {
        t = 0;
        return k(1) + t * t;
    }

    function preIncrement() public pure returns (uint) {
        uint a = 1;
        return ++a + a;
    }

    function postIncrement() public pure returns (uint) {
        uint a = 1;
        return a++ + a;
    }

    function incrementRight() public pure returns (uint) {
        uint a = 1;
        return a * 10 + ++a;
    }

    function assignmentOperand() public pure returns (uint) {
        uint a = 1;
        return (a = 5) * 10 + a;
    }

    // Assignments

    function indexAssign() public returns (uint) {
        t = 0;
        fa[v(1)] = v(2);
        return t;
    }

    function mappingAssign() public returns (uint) {
        t = 0;
        m[v(1)] = v(2);
        return t;
    }

    function nestedIndexAssign() public returns (uint) {
        t = 0;
        ga[v(1)][v(2)] = v(3);
        return t;
    }

    function nestedMappingAssign() public returns (uint) {
        t = 0;
        mm[v(1)][v(2)] = v(3);
        return t;
    }

    function memberAssign() public returns (uint) {
        t = 0;
        sa[v(1)].a = v(2);
        return t;
    }

    function compoundIndexAssign() public returns (uint) {
        t = 0;
        fa[v(1)] += v(2);
        return t;
    }

    function compoundStateValue() public returns (uint) {
        t = 0;
        q = 1;
        q += setQ();
        return q;
    }

    function indexSideEffect() public returns (uint) {
        uint i = 1;
        fa[1] = 0;
        fa[2] = 0;
        fa[i] = i++;
        return fa[1] * 10 + fa[2];
    }

    function tupleAssign() public returns (uint) {
        t = 0;
        (fa[v(1)], fa[v(2)]) = (v(3), v(4));
        return t;
    }

    function tupleDeclaration() public returns (uint) {
        t = 0;
        (uint a, uint b) = (v(1), v(2));
        return t + a - a + b - b;
    }

    function memoryIndexAssign() public returns (uint) {
        t = 0;
        memoryArray(1)[v(2)] = v(3);
        return t;
    }

    function pushArgument() public returns (uint) {
        t = 0;
        arrs[v(1)].push(v(2));
        return t;
    }

    // Calls

    function internalArgs() public returns (uint) {
        t = 0;
        two(v(1), v(2));
        return t;
    }

    function externalArgs() public returns (uint) {
        t = 0;
        this.ext(v(1), v(2));
        return t;
    }

    function externalTarget() public returns (uint) {
        t = 0;
        self(1).ext(v(2), v(3));
        return t;
    }

    function pointerTarget() public returns (uint) {
        t = 0;
        pointer(1)(v(2));
        return t;
    }

    function libraryArgs() public returns (uint) {
        t = 0;
        v(1).plus(v(2));
        return t;
    }

    function newArgs() public returns (uint) {
        t = 0;
        new Made(v(1), v(2));
        return t;
    }

    function structArgs() public returns (uint) {
        t = 0;
        S memory s = S(v(1), v(2));
        return t + s.a - s.a;
    }

    function addmodArgs() public returns (uint) {
        t = 0;
        addmod(v(1), v(2), v(3));
        return t;
    }

    function mulmodArgs() public returns (uint) {
        t = 0;
        mulmod(v(1), v(2), v(3));
        return t;
    }

    function addmodValues() public pure returns (uint) {
        uint x = 3;
        return addmod(++x, ++x, x) * 10 + mulmod(++x, ++x, x);
    }

    function encodeArgs() public returns (uint) {
        t = 0;
        abi.encode(v(1), v(2));
        return t;
    }

    function encodePackedArgs() public returns (uint) {
        t = 0;
        abi.encodePacked(v(1), v(2));
        return t;
    }

    function hashArgs() public returns (uint) {
        t = 0;
        keccak256(abi.encodePacked(v(1), v(2)));
        return t;
    }

    // Events

    function eventArgs() public returns (uint) {
        t = 0;
        emit Two(v(1), v(2));
        return t;
    }

    function indexedEventArgs() public returns (uint) {
        t = 0;
        emit TwoIndexed(v(1), v(2));
        return t;
    }

    function mixedEventArgs() public returns (uint) {
        t = 0;
        emit Mixed(v(1), v(2), v(3), v(4));
        return t;
    }

    // Literals, accesses and conditionals

    function tupleLiteral() public returns (uint) {
        t = 0;
        (uint a, uint b) = (k(1), k(2));
        return a * 1000 + b;
    }

    function arrayLiteral() public returns (uint) {
        t = 0;
        uint[3] memory a = [v(1), v(2), v(3)];
        return t + a[0] - a[0];
    }

    function memoryIndexRead() public returns (uint) {
        t = 0;
        memoryArray(1)[v(2)];
        return t;
    }

    function mappingRead() public returns (uint) {
        t = 0;
        mm[v(1)][v(2)];
        return t;
    }

    function ternary() public returns (uint) {
        t = 0;
        v(1) > 0 ? v(2) : v(3);
        return t;
    }

    function returnTuple() public returns (uint, uint) {
        t = 0;
        return (k(1), k(2));
    }

    function libraryCallArgs() public returns (uint) {
        t = 0;
        Lib.plus(v(1), v(2));
        return t;
    }

    function boundStorageArgs() public returns (uint) {
        t = 0;
        sa[v(1)].first(v(2));
        return t;
    }

    function nestedArgs() public returns (uint) {
        t = 0;
        two(v(1) + v(2), v(3));
        return t;
    }

    function ecrecoverArgs() public returns (uint) {
        t = 0;
        ecrecover(bytes32(v(1)), uint8(v(2)), bytes32(v(3)), bytes32(v(4)));
        return t;
    }

    function compoundShift() public returns (uint) {
        t = 0;
        fa[v(1)] <<= v(2);
        return t;
    }

    function unaryOperand() public returns (uint) {
        t = 0;
        ~v(1) ^ v(2);
        return t;
    }

    function indexOfCall() public returns (uint) {
        t = 0;
        fa[v(1)] + v(2);
        return t;
    }

    function setFa() internal returns (uint) {
        fa[0] = 7;
        return 1;
    }

    function retarget() internal returns (uint) {
        target = Expressions(address(0));
        return 1;
    }

    function readThenCall() public returns (uint) {
        t = 5;
        return t + k(1);
    }

    function storageReadThenCall() public returns (uint) {
        fa[0] = 5;
        return fa[0] * 10 + setFa();
    }

    function callThenRead() public returns (uint) {
        t = 5;
        return k(1) + t;
    }

    function targetThenArgs() public returns (uint) {
        target = this;
        return target.ext(retarget(), 2);
    }

    function namedArgs() public returns (uint) {
        t = 0;
        two({b: v(2), a: v(1)});
        return t;
    }

    // Tuple components are stored right to left in both pipelines: the first one wins

    function pairOf() internal pure returns (uint, uint) {
        return (1, 2);
    }

    function tupleSameTarget() public returns (uint) {
        (q, q, q) = (1, 2, 3);
        return q;
    }

    function unpackSameTarget() public returns (uint) {
        (q, q) = pairOf();
        return q;
    }

    function tupleSameElement() public returns (uint) {
        uint i = 0;
        (fa[i], fa[0]) = (1, 2);
        return fa[0];
    }
}
