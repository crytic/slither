// crytic/slither#126: a call to a view function cannot reenter to change state
// @benchmark-solc 0.5.17
// @benchmark-class same-function
// @benchmark-expect none
pragma solidity ^0.5.0;

contract ViewOnly {
    uint256 public myVar = 0;

    function safeFunction() external view returns (uint256) {
        return myVar;
    }

    function notCalled() external {
        myVar = 5;
    }
}

contract Main {
    uint256 public stateVariable;
    ViewOnly public viewOnly;

    function mainFunction() external {
        uint256 previous = stateVariable;
        viewOnly.safeFunction();
        stateVariable = previous + 1;
    }
}
