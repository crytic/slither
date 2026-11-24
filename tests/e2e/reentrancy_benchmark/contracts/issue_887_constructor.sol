// crytic/slither#887: a constructor cannot be reentered
// @benchmark-solc 0.8.28
// @benchmark-class same-function
// @benchmark-expect none
pragma solidity 0.8.28;

contract Init {
    bool public initialized;

    constructor(address hook) {
        require(!initialized);
        (bool ok, ) = hook.call("");
        require(ok);
        initialized = true;
    }
}
