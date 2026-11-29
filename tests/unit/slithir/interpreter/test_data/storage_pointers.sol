// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Storage and memory pointer edge cases for the points-to oracle, after solc's semantic tests
// (storage/, structs/, array/, libraries/) and Slither issues on aliasing (crytic/slither#70,
// #112, #270, #515, #1697)

struct Node {
    uint128 value;
    uint64 tag;
    uint256[] children;
    mapping(uint256 => uint256) weights;
}

library Tree {
    // A public library function: called by DELEGATECALL, it receives the storage slot
    function grow(Node storage n, uint256 v) public returns (uint256) {
        n.children.push(v);
        n.weights[v] += 1;
        return n.children.length;
    }

    // An internal one is inlined
    function last(Node storage n) internal view returns (uint256) {
        return n.children.length == 0 ? 0 : n.children[n.children.length - 1];
    }

    function kids(Node storage n) internal view returns (uint256[] storage) {
        return n.children;
    }
}

contract Pointers {
    using Tree for Node;

    struct Pair {
        Node left;
        Node right;
    }

    struct Point {
        uint256 x;
        uint256 y;
    }

    Node root;
    Node other;
    Node[] nodes;
    mapping(address => Node) byOwner;
    mapping(uint256 => mapping(uint256 => Pair)) pairs;
    uint256[][] grid;
    bytes raw;
    uint256 public trace;

    constructor() {
        nodes.push();
        grid.push();
    }

    // #112: a pointer returned by a function that picks between two state variables
    function pick(bool useRoot) internal view returns (Node storage n) {
        n = useRoot ? root : other;
    }

    // #270: a storage parameter bound to a mapping element at the call site
    function setValue(Node storage n, uint128 v) internal {
        n.value = v;
    }

    function branches(bool c, uint128 v) external {
        Node storage p = root;
        Node storage q = p;
        if (c) {
            q = nodes[nodes.length - 1];
        }
        q.value = v;
        p.tag = uint64(v);
        pick(!c).children.push(v);
        setValue(byOwner[msg.sender], v);
        trace += q.value + p.tag;
    }

    function loops(uint8 n) external {
        Node storage p = other;
        for (uint256 i = 0; i < n % 4; i++) {
            p.value += 1;
            p = nodes.push();
            p.tag = uint64(i);
        }
        trace += p.tag;
    }

    function nested(uint256 a, uint256 b, bool left) external {
        Pair storage pair = pairs[a][b];
        Node storage side = left ? pair.left : pair.right;
        side.weights[a] = b;
        uint256[] storage kids = side.children;
        kids.push(a);
        kids[kids.length - 1] += b;
        trace += side.weights[a] + kids.length;
    }

    function rows(uint256 i, uint256 v) external {
        uint256[] storage row = grid[i % grid.length];
        row.push(v);
        grid.push().push(v + 1);
        trace += row.length;
    }

    function libraries(uint256 v) external {
        uint256 count = root.grow(v);
        other.grow(v + 1);
        uint256[] storage k = Tree.kids(root);
        trace += count + root.last() + k[v % k.length];
    }

    function tuple(bool c) external {
        (Node storage x, Node storage y) = c ? (root, other) : (other, root);
        x.value = 1;
        y.value = 2;
        trace += x.value * 10 + y.value;
    }

    function bytesAlias(bytes1 b) external {
        raw.push(b);
        string storage text = string(raw);
        trace += bytes(text).length;
    }

    function deletes(uint256 i) external {
        Node storage n = nodes[i % nodes.length];
        n.value = 7;
        delete n.value;
        delete nodes[i % nodes.length];
        trace += n.value;
    }

    // #1697: memory is passed by reference to internal functions, storage copied into memory
    function bump(Point memory p, uint256 v) internal pure returns (Point memory) {
        p.x += v;
        return p;
    }

    function memoryAliases(uint256 v, bool c) external {
        Point memory a = Point(v, 1);
        Point memory b = a;
        if (c) {
            b = Point(2, v);
        }
        Point memory d = bump(b, v);
        uint256[] memory xs = new uint256[](2);
        uint256[] memory ys = xs;
        ys[1] = d.x;
        trace += a.x + xs[1] + uint256(root.value);
    }
}

contract Libraries {
    using Tree for Node;

    Node[] forest;

    modifier grows(Node storage n, uint256 v) {
        n.grow(v);
        _;
    }

    function plant(uint256 v) external {
        forest.push();
        Node storage n = forest[forest.length - 1];
        n.grow(v);
        n.weights[v] += 3;
    }

    function tend(uint256 i) external grows(forest[i % (forest.length + 1)], i) {
        forest[i % forest.length].tag += 1;
    }
}
