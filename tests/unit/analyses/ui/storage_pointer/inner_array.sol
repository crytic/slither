//@ known-bug: storage_pointer: a pointer to an array that is an element of a mapping or an array is not tracked
// grid[i] and rows[i] are storage arrays: pushing through a pointer to one writes the
// state variable. A pointer to a state array itself is tracked (local_pointers.sol).

contract InnerArray {
    uint256[][] grid;
    mapping(uint256 => uint256[]) rows;

    function inArray(uint256 i) external { //~ writes: grid
        uint256[] storage row = grid[i]; //~ points-to: row -> grid
        row.push(i);
    }

    function inMapping(uint256 i) external { //~ writes: rows
        uint256[] storage row = rows[i]; //~ points-to: row -> rows
        row.push(i);
    }
}
