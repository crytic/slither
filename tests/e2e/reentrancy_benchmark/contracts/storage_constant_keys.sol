// Mapping entries with different constant keys are distinct slots
// @benchmark-solc 0.8.28
// @benchmark-class storage-paths
// @benchmark-expect none
pragma solidity 0.8.28;

interface IHook {
    function hook() external;
}

contract Slots {
    mapping(uint256 => uint256) slots;
    IHook hook;

    function copy() external {
        uint256 first = slots[1];
        hook.hook();
        slots[2] = first;
    }
}
