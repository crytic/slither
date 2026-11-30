// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// various/different_call_type_transient.sol: a static call (staticcall, a call of a view
// function) fails when the callee writes storage or transient storage, even the value already
// there
contract B {
    uint256 transient public t;
    uint256 public s;

    function setTransient(uint256 v) public {
        t = v;
    }

    function setStorage(uint256 v) public {
        s = v;
    }
}

interface ViewB {
    function setStorage(uint256 v) external view;
}

contract C {
    B b = new B();

    function lowLevel() public view returns (bool, bool) {
        (bool t, ) = address(b).staticcall(abi.encodeCall(B.setTransient, (0)));
        (bool s, ) = address(b).staticcall(abi.encodeCall(B.setStorage, (1)));
        return (t, s);
    }

    function viewCall() public returns (bool) {
        try ViewB(address(b)).setStorage(2) {
            return true;
        } catch {
            return false;
        }
    }

    function inAssembly() public view returns (bool ok) {
        address target = address(b);
        bytes memory data = abi.encodeCall(B.setStorage, (3));
        assembly {
            ok := staticcall(gas(), target, add(data, 32), mload(data), 0, 0)
        }
    }

    function encodeCall(uint256 a, bool c) public view returns (bool, bool) {
        function(uint256) external f = b.setStorage;
        bytes memory viaPointer = abi.encodeCall(f, (a));
        bytes memory viaThis = abi.encodeCall(this.encodeCall, (a, c));
        return (
            keccak256(viaPointer) == keccak256(abi.encodeWithSelector(B.setStorage.selector, a)),
            keccak256(viaThis) == keccak256(abi.encodeWithSelector(this.encodeCall.selector, a, c))
        );
    }
}
// ----
// lowLevel() -> false, false
// viewCall() -> false
// inAssembly() -> false
// encodeCall(uint256,bool): 7, true -> true, true
