// solc 0.8.28
pragma solidity ^0.8.0;

interface I {
    function f(uint256) external returns (uint256, bool);
    function g() external payable returns (uint256);
}

contract D {
    constructor(uint256) {}
}

contract T {
    uint256 s;

    function clauses(I i) external returns (uint256 r) {
        r = 1;
        try i.f(3) returns (uint256 a, bool b) {
            r = b ? a : 0;
        } catch Error(string memory reason) {
            r = bytes(reason).length;
        } catch Panic(uint256 code) {
            r = code;
        } catch (bytes memory data) {
            r = data.length;
        }
        r += 1;
    }

    function bare(I i) external returns (uint256 v) {
        try i.g() returns (uint256 x) {
            v = x;
        } catch {
            v = 7;
        }
    }

    function creation() external {
        try new D{salt: bytes32(0)}(1) returns (D d) {
            s = uint256(uint160(address(d)));
        } catch {
            s = 2;
        }
    }

    function nested(I i) external returns (uint256 v) {
        try i.g() returns (uint256 x) {
            v = x;
        } catch {
            try i.g() returns (uint256 y) {
                v = y;
            } catch {
                v = 0;
            }
        }
    }

    function allReturn(I i) external returns (uint256) {
        try i.g() returns (uint256 x) {
            return x;
        } catch {
            return 0;
        }
    }

    function ternary(I i, bool c) external returns (uint256 v) {
        try i.g{value: c ? 1 : 2}() returns (uint256 x) {
            v = x;
        } catch {
            v = 3;
        }
    }

    function stateRead(I i) external returns (uint256 v) {
        s = 1;
        try i.g() returns (uint256 x) {
            v = x;
        } catch {
            v = s;
        }
        v += s;
    }
}
