// crytic/slither#887: a constructor cannot be reentered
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
