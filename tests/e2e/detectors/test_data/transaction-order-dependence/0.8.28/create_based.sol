// Create-based reentrancy: the new contract's constructor calls a user-supplied hook
pragma solidity 0.8.28;

interface IHook {
    function onCreate() external;
}

contract Child {
    constructor(IHook hook) {
        hook.onCreate();
    }
}

contract Factory {
    uint256 public deployed;
    mapping(uint256 => address) public children;

    function deploy(IHook hook) external {
        uint256 index = deployed;
        Child child = new Child(hook);
        children[index] = address(child);
        deployed = index + 1;
    }
}
