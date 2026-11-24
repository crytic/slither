// crytic/slither#127: this.f() is followed into f, which only reenters if it makes an external call
// @benchmark-solc 0.5.17
// @benchmark-class internal-call
// @benchmark-expect reentrancy-no-eth SelfCaller.bad counter
pragma solidity ^0.5.0;

contract SelfCaller {
    uint256 public counter;
    uint256 public other;
    address target;

    function good() external {
        uint256 c = counter;
        this.noExternalCall();
        counter = c + 1;
    }

    function noExternalCall() external {
        other = 5;
    }

    function bad() external {
        uint256 c = counter;
        this.externalCall();
        counter = c + 1;
    }

    function externalCall() external {
        _call();
    }

    function _call() internal {
        (bool ok, ) = target.call("");
        require(ok);
    }
}
