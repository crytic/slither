// Data flows the data-dependency oracle checks (test_taint_oracle.py): arithmetic, storage
// across transactions, packed struct fields, tuples returned by internal calls, memory
// elements, loops, `super` calls and field reads.

contract Base {
    uint64 public baseCount;

    function step(uint256 x) internal virtual returns (uint256) {
        baseCount += 1;
        return x ^ 0x55;
    }
}

contract Flows is Base {
    struct S { uint128 a; uint128 b; }
    struct Rec { uint256 a; bytes16 m2; }

    uint256 public total;
    mapping(address => uint256) public balances;
    mapping(uint8 => Rec) recs;
    S s;
    uint256[] arr;

    function deposit(uint256 amount) public payable {
        balances[msg.sender] += amount + msg.value;
        total = total + amount;
    }

    function helper(uint256 x, uint256 y) internal pure returns (uint256, uint256) {
        return (x + 1, y * 2);
    }

    function pair(uint256 p, uint256 q) public returns (uint256) {
        (uint256 u, uint256 v) = helper(p, q);
        s.a = uint128(u);
        s.b = uint128(v);
        arr.push(p);
        return u;
    }

    function readB() public view returns (uint256) {
        uint256 r = s.b;
        return r + total;
    }

    function mem(uint256 k) public pure returns (uint256) {
        uint256[] memory m = new uint256[](3);
        m[1] = k;
        return m[1] + m[0];
    }

    function loop(uint256 n) public returns (uint256 acc) {
        for (uint256 i = 0; i < n % 5; i++) {
            acc += i + n;
        }
        total = acc;
    }

    function step(uint256 x) internal override returns (uint256) {
        total = total * 3 + 2;
        return super.step(x) + 1;
    }

    function stepped(uint256 x) public returns (uint256) {
        return step(x);
    }

    function setRec(uint8 k, bytes16 v) public {
        recs[k].m2 = v;
    }

    // A public function also called internally reads its parameter's entry merge
    function idem(uint256 b) public pure returns (uint256 x) {
        x = b;
    }

    function callsIdem() public pure returns (uint256 x) {
        uint8 a = 0x78;
        x = idem(a);
    }

    function swap() public {
        (recs[202].m2, recs[0].m2) = (recs[0].m2, recs[202].m2);
    }
}
