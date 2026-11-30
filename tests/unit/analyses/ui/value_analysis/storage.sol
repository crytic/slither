// Constant state variables, conversions between addresses and contract types
// (value_transfer.py), and what a state variable holds between transactions
// (storage_values.py, the `storage` qualifier).

interface IToken {
    function f() external;
}

contract Constants {
    address constant ZERO = address(0);
    uint256 constant LIMIT = 10 + 5;

    function folded(address a) external pure returns (address) {
        require(a != ZERO);
        return a; //~ value: a != 0
    }

    function limit() external pure returns (uint256) {
        return LIMIT; //~ value: LIMIT == 15
    }

    // IToken(address(0)) keeps the value zero
    function contractType(IToken t) external pure returns (IToken) {
        require(t != IToken(address(0)));
        return t; //~ value: t != 0
    }
}

contract Storage {
    address owner;
    address immutable signer;
    address admin;
    address pending;
    address sometimes;

    constructor(address s, bool flag) {
        owner = msg.sender;
        require(s != address(0));
        signer = s;
        if (flag) {
            sometimes = s;
        }
    }

    function setAdmin(address a) external {
        admin = a;
    }

    // checked, but the constructor may leave it zero
    function setSometimes(address c) external {
        require(c != address(0));
        sometimes = c;
    }

    function reads() external view returns (address, address, address, address, address) {
        return (owner, signer, admin, pending, sometimes); //~ value(storage): owner != 0
        //~| value(storage): signer != 0
        //~| !value(storage): admin != 0
        //~| value(storage): pending == 0
        //~| !value(storage): sometimes != 0
        //~| !value: owner != 0
    }

    // the invariant holds after a write in the same function too
    function rewrite(address next) external returns (address) {
        require(next != address(0));
        admin = next;
        return owner; //~ value(storage): owner != 0
    }
}

contract Base {
    address owner;

    constructor() {
        owner = msg.sender;
    }
}

// a base constructor initializes the variable
contract Derived is Base {
    function read() external view returns (address) {
        return owner; //~ value(storage): owner != 0
    }
}

// a write of zero (renouncing) breaks the invariant
contract Renounce {
    address owner;

    constructor() {
        owner = msg.sender;
    }

    function renounce() external {
        require(msg.sender == owner);
        owner = address(0);
    }

    function read() external view returns (address) {
        return owner; //~ !value(storage): owner != 0
    }
}

// so does a write through inline assembly
contract RawStore {
    address owner;

    constructor() {
        owner = msg.sender;
    }

    function raw(uint256 word) external {
        assembly {
            sstore(owner.slot, word)
        }
    }

    function read() external view returns (address) {
        return owner; //~ !value(storage): owner != 0
    }
}

// a function the constructor calls may run before the write
contract EarlyRead {
    address owner;
    address seen;

    constructor() {
        seen = peek();
        owner = msg.sender;
    }

    function peek() internal view returns (address) {
        return owner; //~ !value(storage): owner != 0
    }
}
