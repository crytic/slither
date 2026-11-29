//@ known-bug: storage_pointer: an uninitialized storage pointer (solc < 0.5) is not mapped to slot 0
//@ solc: 0.4.24
// Before 0.5 an uninitialized local struct is a storage pointer to slot 0, the slot of
// the first state variable: writing through it overwrites owner.

contract Uninitialized {
    address owner;
    struct Info { uint256 count; }

    function write() public { //~ writes: owner
        Info p;
        p.count = 1;
    }
}
