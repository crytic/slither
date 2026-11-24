// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.4;

// Hand-written stress test for the SlithIR interpreter, compared against solc bytecode.
library Math {
    function clampedAdd(uint8 a, uint8 b) internal pure returns (uint8) {
        unchecked {
            uint8 c = a + b;
            return c < a ? type(uint8).max : c;
        }
    }

    function bump(uint256[] storage values, uint256 by) internal {
        for (uint256 i = 0; i < values.length; i++) {
            values[i] += by;
        }
    }
}

contract Counter {
    uint256 public count;
    event Counted(address indexed by, uint256 count);

    function increment(uint256 by) external returns (uint256) {
        require(by < 1000, "too much");
        count += by;
        emit Counted(msg.sender, count);
        return count;
    }
}

abstract contract Owned {
    address public owner;
    uint32 public calls;

    constructor(address initial) {
        owner = initial;
    }

    modifier counted() {
        calls += 1;
        _;
        calls += 100;
    }

    function describe() public view virtual returns (bytes32) {
        return bytes32(uint256(uint160(owner)));
    }
}

contract Semantics is Owned {
    using Math for uint256[];

    enum Phase { Init, Running, Done }
    struct Entry {
        uint64 amount;
        bool active;
        bytes4 tag;
        string label;
        uint16[] history;
    }

    error Rejected(uint256 code, bytes4 tag);
    event Stored(uint256 indexed key, string indexed label, Entry entry);

    uint8 public small = 250;
    int16 public signedValue = -300;
    bytes3 public code3 = 0xabcdef;
    address[3] public trio;
    uint24[11] public triples;
    Phase public phase;
    uint256[] public values;
    mapping(uint256 => Entry) public entries;
    mapping(address => mapping(uint8 => int128)) public nested;
    bytes public blob;
    string public text = "initial";
    Counter public counter;

    constructor() Owned(address(0xbeef)) {
        counter = new Counter();
        values.push(1);
        values.push(2);
        trio[2] = msg.sender;
        triples[10] = 0xabcdef;
    }

    function store(uint256 key, uint64 amount, bytes4 tag, string calldata label) external counted {
        if (tag == bytes4(0)) revert Rejected(key, tag);
        Entry storage entry = entries[key];
        entry.amount = amount;
        entry.active = !entry.active;
        entry.tag = tag;
        entry.label = label;
        entry.history.push(uint16(amount));
        emit Stored(key, label, entry);
    }

    function copyAndClear(uint256 from, uint256 to) external returns (uint64, uint256) {
        Entry memory snapshot = entries[from];
        snapshot.amount += 1;
        entries[to] = snapshot;
        delete entries[from];
        return (entries[to].amount, entries[to].history.length);
    }

    function arithmetic(int16 a, uint8 b, int256 c) external returns (int256, uint8, int16, uint256) {
        signedValue = a / -int16(uint16(b) + 1);
        small = Math.clampedAdd(small, b);
        int256 shifted = c >> b;
        uint256 mixed = uint256(int256(a)) ^ (uint256(b) << 250);
        unchecked {
            mixed = mixed * 3 - 7;
        }
        return (shifted, small, signedValue, mixed);
    }

    function conversions(uint256 x) external returns (bytes4, uint32, int8, bytes32, address) {
        code3 = bytes3(uint24(x));
        bytes4 widened = code3;
        phase = Phase(x % 3);
        return (widened, uint32(bytes4(bytes32(x))), int8(int256(x)), keccak256(abi.encodePacked(x, small)), address(uint160(x)));
    }

    function arrays(uint256 n, uint24 value) external returns (uint256, uint24, bytes memory) {
        values.bump(n);
        if (values.length > 3) {
            values.pop();
        } else {
            values.push(n);
        }
        triples[n % 11] = value;
        blob.push(bytes1(uint8(n)));
        if (blob.length > 33) {
            delete blob;
        }
        uint256[] memory copy = values;
        copy[0] = 999;
        return (values[0] + copy.length, triples[n % 11], abi.encode(copy, blob));
    }

    function swapAndTernary(uint8 key, int128 v) external returns (int128, int128) {
        int128 local = nested[msg.sender][key];
        (local, nested[msg.sender][key]) = (nested[msg.sender][key] + v, local - v);
        return (local, local > 0 ? nested[msg.sender][key] : -local);
    }

    function strings(string memory suffix) external returns (string memory, uint256) {
        text = string(abi.encodePacked(text, suffix));
        if (bytes(text).length > 40) {
            text = "reset";
        }
        return (text, bytes(text).length);
    }

    function callOut(uint256 by) external returns (uint256 total, bool ok) {
        try counter.increment(by) returns (uint256 value) {
            total = value;
            ok = true;
        } catch Error(string memory reason) {
            total = bytes(reason).length;
        }
        total += this.describe() == bytes32(0) ? 0 : 1;
    }

    function loops(uint8 limit) external pure returns (uint256 acc) {
        uint256 i;
        while (true) {
            i++;
            if (i % 2 == 0) {
                continue;
            }
            acc = acc * 31 + i;
            if (i >= limit % 16) {
                break;
            }
        }
        do {
            acc ^= i << 3;
            i--;
        } while (i > 10);
    }

    function describe() public view override returns (bytes32) {
        return keccak256(abi.encode(super.describe(), calls));
    }
}

