==== Source: lib.sol ====
library Errors { error NotOwner(address caller); }
struct S { uint a; }
function free(uint a) pure returns (uint) { return a; }
function free(bool b) pure returns (bool) { return b; }
==== Source: other.sol ====
contract Errors { error Other(); }
==== Source: main.sol ====
// An alias only introduces its local name (crytic/slither#3163)
import { Errors as ErrorsLib, S as T, free } from "lib.sol";
import "other.sol" as O;
import * as L from "lib.sol";
library Errors { error Unrelated(); }
contract Vault {
    function withdraw(uint amount) external view returns (uint) {
        if (amount == 0) revert ErrorsLib.NotOwner(msg.sender);
        if (amount == 1) revert Errors.Unrelated();
        if (amount == 2) revert O.Errors.Other();
        T memory t = T(amount);
        L.S memory s = L.S(free(t.a));
        return s.a + (free(true) ? 1 : 0) + L.free(1);
    }
}
