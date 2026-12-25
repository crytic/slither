import {Bad as BadToken} from "./custom_error_same_signature_import.sol";

error Bad(address account);

contract C {
    function f(address account) external pure {
        revert Bad(account);
    }
}
