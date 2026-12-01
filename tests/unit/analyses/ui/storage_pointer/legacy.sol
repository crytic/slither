//@ solc: 0.4.24
pragma solidity ^0.4.24;

library Set {
    struct Data {
        mapping(uint256 => bool) flags;
        uint256[] values;
    }

    function insert(Data storage self, uint256 value) internal {
        self.flags[value] = true;
        self.values.push(value);
    }

    function clear(Data storage self) public {
        self.values.length = 0;
    }
}

contract Legacy {
    using Set for Set.Data;

    struct Info {
        uint256 count;
    }

    Set.Data knownValues;
    Set.Data otherValues;
    Info info;

    function register(uint256 value) public { //~ writes: knownValues
        knownValues.insert(value);
    }

    function reset() public { //~ writes: otherValues
        otherValues.clear();
    }

    function bump() public { //~ writes: info
        // Local structs default to storage pointers before 0.5
        Info p = info;
        p.count += 1;
    }
}
