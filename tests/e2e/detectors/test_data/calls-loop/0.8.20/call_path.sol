// crytic/slither#1468: the finding is in a helper without a loop; the call path shows the
// entry point and the loop that reach it
interface IToken {
    function balanceOf(address) external view returns (uint256);
}

contract CallPath {
    IToken token;
    address[] accounts;

    function _hasBalance(address account) internal view returns (bool) {
        if (token.balanceOf(account) > 0) {
            return true;
        }
        return false;
    }

    function _check(address account) internal view returns (bool) {
        return _hasBalance(account);
    }

    // Not reported: no loop
    function single(address account) external view returns (bool) {
        return _hasBalance(account);
    }

    function all() external view returns (uint256 count) {
        for (uint256 i = 0; i < accounts.length; i++) {
            if (_check(accounts[i])) {
                count++;
            }
        }
    }
}
