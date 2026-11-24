// SPDX-License-Identifier: MIT
pragma solidity >=0.6.0;

// IR gaps found by the interpreter: calldata slices, anonymous events, function pointers,
// constant members and base constructor arguments.

contract Slices {
    event Sliced(bytes data);
    event Raw(bytes32 indexed tag, uint256 value) anonymous;

    function tail(bytes calldata data) external pure returns (bytes memory) {
        return data[4:];
    }

    function window(bytes calldata data, uint8 start, uint8 end) external pure returns (bytes memory) {
        return data[start:end];
    }

    function head(bytes calldata data, uint8 end) external returns (uint256) {
        bytes memory part = data[:end];
        emit Sliced(part);
        return part.length;
    }

    function arguments(uint256 a, uint256 b) external pure returns (uint256, uint256) {
        return abi.decode(msg.data[4:], (uint256, uint256));
    }

    function items(uint16[] calldata values, uint8 start) external pure returns (uint16[] memory) {
        return values[start:];
    }

    function emitRaw(uint256 value) external {
        emit Raw(bytes32(value), value);
    }
}

interface Shape {
    function area() external view returns (uint256);
}

contract Members {
    uint256 public stored = 3;

    function area() external view returns (uint256) {
        return stored * 2;
    }

    function selectors() external pure returns (bytes4, bytes4, bytes4) {
        return (this.area.selector, Shape.area.selector, type(Shape).interfaceId);
    }

    function balances() external view returns (uint256, uint256) {
        return (address(this).balance, msg.sender.balance);
    }

    function code() external pure returns (bytes32) {
        return keccak256(type(Child).creationCode);
    }

    function hexLiteral() external pure returns (bytes memory, bytes2) {
        return (hex"ff00ab", hex"abcd");
    }
}

contract Child {
    uint256 public value = 1;
}
contract Pointers {
    function() external view returns (uint256) stored;
    uint256 public seed = 5;

    function value() external view returns (uint256) {
        return seed;
    }

    function store() external {
        stored = this.value;
    }

    function callStored() external view returns (uint256) {
        return stored();
    }

    function pointer() external view returns (function() external view returns (uint256)) {
        return this.value;
    }

    function double(uint256 x) internal pure returns (uint256) {
        return 2 * x;
    }

    function internalPointer(uint8 x, bool zero) external pure returns (uint256) {
        function(uint256) internal pure returns (uint256) f;
        if (!zero) {
            f = double;
        }
        return f(x);
    }
}
contract Root {
    uint256 public trace;
    uint256 public seed = 7;

    constructor(uint256 x) {
        trace = trace * 100 + x + seed;
    }

    function note(uint256 v) internal returns (uint256) {
        trace = trace * 100 + v;
        return v;
    }
}

contract ViaList is Root(42) {
    uint256 public own = 3;
}

contract Middle is Root {
    constructor(uint256 y) Root(note(y + 1)) {
        trace = trace * 100 + 9;
    }
}

contract Leaf is Middle(5) {
    uint256 public extra = 4;
}

contract Named {
    string public name;

    constructor(string memory n) {
        name = n;
    }
}

contract Owned {
    address public owner;

    constructor(address o) {
        owner = o;
    }
}

contract Token is Named, Owned {
    constructor() Owned(msg.sender) Named("token") {}
}

contract Token2 is Named("t2"), Owned {
    constructor(address o) Owned(o) {}
}
