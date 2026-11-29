// Storage pointers: what each may point to and what writing through it writes.
// The analysis is flow-insensitive and tracks whole state variables (pointer_analysis.py).

library Lists {
    struct List { uint256[] items; }

    function at(mapping(uint256 => List) storage lists, uint256 id) internal view returns (List storage) {
        return lists[id];
    }

    function add(List storage list, uint256 v) internal {
        list.items.push(v);
    }
}

contract Aliasing {
    using Lists for Lists.List;

    struct S { uint256 x; uint256 y; }

    S first;
    S second;
    mapping(address => mapping(uint256 => S)) nested;
    S[] all;
    mapping(uint256 => Lists.List) lists;
    uint256 untouched;

    function nestedMapping(address a, uint256 i) external { //~ writes: nested
        S storage p = nested[a][i]; //~ points-to: p -> nested
        p.x = 1;
    }

    // Flow-sensitive: the write goes through the version of p that points to second (the
    // points-to set of a variable is the union over its versions)
    function repointThenWrite() external { //~ writes: second
        S storage p = first; //~ points-to: p -> first, second
        p = second;
        p.y = 2;
    }

    function inLoop(uint256 n) external { //~ writes: first, second
        S storage p = first;
        for (uint256 i = 0; i < n; i++) {
            p = i % 2 == 0 ? first : second;
        }
        p.x = n;
    }

    function arrayElement(uint256 i) external { //~ writes: all
        S storage p = all[i]; //~ points-to: p -> all
        delete p.x;
    }

    function tupleOfPointers() external { //~ writes: second
        (S storage a, S storage b) = (first, second); //~ points-to: a -> first
        //~| points-to: b -> second
        b.x = 3;
    }

    // A pointer returned by a library function, then passed to another one
    function chained(uint256 id, uint256 v) external { //~ writes: lists
        Lists.List storage list = Lists.at(lists, id); //~ points-to: list -> lists
        list.add(v);
    }

    function copyToMemory() external view returns (uint256) { //~ writes:
        //~| reads: first
        S memory m = first;
        m.x = 5;
        return m.x;
    }

    function storageToStorage() external { //~ writes: second
        //~| reads: first
        second = first;
    }
}
