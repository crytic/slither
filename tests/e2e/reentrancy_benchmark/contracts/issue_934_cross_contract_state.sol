// crytic/slither#934: the state read before the callback lives in another contract of the codebase
// @benchmark-solc 0.8.28
// @benchmark-class cross-contract
// @benchmark-expect reentrancy-no-eth Buggy.run counter
pragma solidity 0.8.28;

contract Counter {
    uint256 public counter;

    function increase() public {
        counter += 1;
    }
}

interface Hook {
    function callback() external;
}

contract Buggy {
    function run(Counter a, Hook b) public {
        require(a.counter() == 0);
        b.callback();
        a.increase();
    }
}
