// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: calls, return data and contract creation
// in inline assembly, the precompiles, and CREATE2 (`new C{salt: s}()`)
contract D {
    uint256 public v;

    constructor(uint256 x) {
        v = x;
    }

    function twice(uint256 x) external pure returns (uint256) {
        require(x < 100, "too big");
        return 2 * x;
    }

    function set(uint256 x) external {
        v = x;
    }
}

contract C {
    uint256 public v;
    D d = new D(1);

    function callTwice(uint256 x) public returns (bool ok, uint256 result, uint256 size) {
        address target = address(d);
        bytes memory data = abi.encodeCall(D.twice, (x));
        assembly {
            ok := staticcall(gas(), target, add(data, 32), mload(data), 0, 32)
            result := mload(0)
            size := returndatasize()
        }
    }

    function revertData() public returns (bytes memory reason) {
        address target = address(d);
        bytes memory data = abi.encodeCall(D.twice, (200));
        assembly {
            pop(call(gas(), target, 0, add(data, 32), mload(data), 0, 0))
            reason := mload(0x40)
            mstore(reason, returndatasize())
            returndatacopy(add(reason, 32), 0, returndatasize())
            mstore(0x40, add(add(reason, 32), returndatasize()))
        }
    }

    function delegate(uint256 x) public returns (uint256) {
        address target = address(d);
        bytes memory data = abi.encodeCall(D.set, (x));
        assembly {
            if iszero(delegatecall(gas(), target, add(data, 32), mload(data), 0, 0)) { revert(0, 0) }
        }
        return v;
    }

    function identity(uint256 x) public view returns (uint256 y) {
        assembly {
            mstore(0, x)
            if iszero(staticcall(gas(), 4, 0, 32, 32, 32)) { revert(0, 0) }
            y := mload(32)
        }
    }

    function sha(uint256 x) public view returns (bool) {
        bytes32 h;
        assembly {
            mstore(0, x)
            if iszero(staticcall(gas(), 2, 0, 32, 0, 32)) { revert(0, 0) }
            h := mload(0)
        }
        return h == sha256(abi.encode(x));
    }

    function create(uint256 x, bytes32 salt) public returns (uint256, uint256, bool) {
        bytes memory code = abi.encodePacked(type(D).creationCode, abi.encode(x));
        address a;
        address b;
        assembly {
            a := create(0, add(code, 32), mload(code))
            b := create2(0, add(code, 32), mload(code), salt)
        }
        address predicted = address(uint160(uint256(keccak256(abi.encodePacked(
            bytes1(0xff), address(this), salt, keccak256(code)
        )))));
        return (D(a).v(), D(b).v(), b == predicted);
    }

    function salted(bytes32 salt) public returns (bool) {
        D e = new D{salt: salt}(7);
        address predicted = address(uint160(uint256(keccak256(abi.encodePacked(
            bytes1(0xff), address(this), salt, keccak256(abi.encodePacked(type(D).creationCode, uint256(7)))
        )))));
        return address(e) == predicted && e.v() == 7;
    }
}
// ----
// callTwice(uint256): 5 -> true, 10, 32
// callTwice(uint256): 500 -> false, 0x08c379a000000000000000000000000000000000000000000000000000000000, 100
// revertData() -> 0x20, 100, 0x08c379a000000000000000000000000000000000000000000000000000000000, 0x0000002000000000000000000000000000000000000000000000000000000000, 0x00000007746f6f20626967000000000000000000000000000000000000000000, 0x0000000000000000000000000000000000000000000000000000000000000000
// delegate(uint256): 9 -> 9
// identity(uint256): 77 -> 77
// sha(uint256): 3 -> true
// create(uint256,bytes32): 5, 0x01 -> 5, 5, true
// salted(bytes32): 0x02 -> true
