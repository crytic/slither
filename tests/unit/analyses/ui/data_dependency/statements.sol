//@ exhaustive: depends
// Data dependency through each kind of statement and expression. Every annotated
// variable lists all the parameters, state and Solidity variables it depends on.

interface IToken {
    function balanceOf(address owner) external view returns (uint256);
}

library Math {
    function double(uint256 x) internal pure returns (uint256) { return x * 2; }
}

contract Statements {
    uint256 stateA;
    uint256 varState;
    uint256 varDependant;
    uint256[] arr;
    mapping(uint256 => uint256) m;

    modifier above(uint256 limit) {
        require(stateA > limit);
        _;
    }

    // crytic/slither#192: a return value reaches the call site
    function foo() public {
        varDependant = bar(); //~ depends: varDependant <- varState
    }

    function bar() internal view returns (uint256) {
        return varState;
    }

    // crytic/slither#399: a local read from state in a function with a modifier
    function withdraw() public above(1) {
        uint256 rID = stateA; //~ depends: rID <- stateA
    }

    // crytic/slither#1719: a named return assigned on two paths
    function named(uint256 x) public view returns (uint256 y) {
        if (x > 0) y = x;
        else y = x + stateA;
        //~^ depends: y <- x, stateA
    }

    // Control dependencies are not data dependencies: n only bounds the loop
    function loop(uint256 n, uint256 unrelated) public view returns (uint256 sum) {
        for (uint256 i = 0; i < n; i++) {
            sum += arr[i]; //~ depends: sum <- arr
            //~| !depends: sum <- n
        }
    }

    function swap(uint256 a, uint256 b) public pure returns (uint256 x, uint256 y) {
        (x, y) = (b, a); //~ depends: x <- b
        //~| depends: y <- a
    }

    function ternary(bool c, uint256 a, uint256 b) public pure returns (uint256 z) {
        z = c ? a : b; //~ depends: z <- a, b
    }

    function writeMapping(uint256 k, uint256 v) public {
        m[k] = v; //~ depends: m <- v
    }

    function push(uint256 v) public {
        arr.push(v); //~ depends: arr <- v
    }

    function hash(uint256 a, uint256 b) public pure returns (bytes32 h) {
        h = keccak256(abi.encode(a)); //~ depends: h <- a
    }

    function decode(bytes calldata data) public pure returns (uint256 x) {
        x = abi.decode(data, (uint256)); //~ depends: x <- data
    }

    function external_(IToken token, address who) public view returns (uint256 r) {
        r = token.balanceOf(who); //~ depends: r <- token, who
    }

    function library_(uint256 x, uint256 other) public pure returns (uint256 y) {
        y = Math.double(x); //~ depends: y <- x
    }

    function delegate(address impl, bytes calldata data) public returns (bytes memory ret) {
        (, ret) = impl.delegatecall(data); //~ depends: ret <- impl, data
    }

    function assembly_(uint256 a, uint256 b) public pure returns (uint256 r) {
        assembly { r := add(a, 1) } //~ depends: r <- a
    }

    function sender() public {
        stateA = uint256(uint160(msg.sender)); //~ depends: stateA <- msg.sender
    }

    function tryCatch(IToken token, address who) public view returns (uint256 out, bytes memory err) {
        try token.balanceOf(who) returns (uint256 v) {
            out = v; //~ depends: out <- token, who
        } catch (bytes memory reason) {
            err = reason;
        }
    }
}
