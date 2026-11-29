// via-IR reverts (Panic 0x41) when an allocation would move the free memory pointer past
// 2**64 - 1; the legacy code generator runs out of gas zeroing the memory (docs:
// ir-breaking-changes, "The new code generator imposes a hard limit").
pragma solidity >=0.8.13;

contract Allocation {
    function huge() public pure returns (uint) {
        uint n = (type(uint64).max - 0x80 - 31) / 32;
        uint[] memory arr = new uint[](n);
        return arr.length;
    }
}
