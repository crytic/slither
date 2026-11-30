contract StorageAlias {
    uint256[] public array;

    // The callee pops the array it receives: the length changes in the loop.
    function viaParameter() public {
        for (uint256 i = 0; i < array.length; i++) {
            shrink(array);
        }
    }

    // A local storage pointer pops the array: the length changes in the loop.
    function viaPointer() public {
        uint256[] storage ptr = array;
        for (uint256 i = 0; i < array.length; i++) {
            ptr.pop();
        }
    }

    function shrink(uint256[] storage arr) internal {
        arr.pop();
    }

    // Reported: the length does not change in the loop.
    function sum() public view returns (uint256 s) {
        for (uint256 i = 0; i < array.length; i++) {
            s += array[i];
        }
    }
}
