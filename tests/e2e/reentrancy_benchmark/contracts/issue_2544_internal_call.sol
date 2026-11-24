// crytic/slither#2544: x is read in re(), the call and the write happen in re2()
// @benchmark-solc 0.8.28
// @benchmark-class internal-call
// @benchmark-expect reentrancy-no-eth T1.re x
pragma solidity 0.8.28;

contract T1 {
    uint256 x;

    function re() external {
        require(x != 9);
        re2();
    }

    function re2() internal {
        (bool ok, ) = address(1).call("");
        ok;
        x = 9;
    }
}
