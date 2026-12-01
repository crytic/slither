// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract LocalPointers {
    struct Inner {
        uint256 x;
    }

    struct Outer {
        Inner inner;
        uint256 z;
    }

    struct Item {
        uint256 a;
        uint256[] list;
    }

    mapping(uint256 => Item) items;
    Outer outer;
    uint256[] arr;
    Item first;
    Item second;
    uint256 unrelated;

    function viaMapping(uint256 id) external { //~ writes: items
        Item storage item = items[id];
        item.a = 1;
    }

    function viaNested() external { //~ writes: outer
        Inner storage inner = outer.inner;
        inner.x = 1;
    }

    function viaArrayPointer(uint256 v) external { //~ writes: arr
        uint256[] storage p = arr;
        p.push(v);
    }

    function viaDelete() external { //~ writes: first
        Item storage p = first;
        delete p.a;
    }

    function viaTernary(bool c) external { //~ writes: first, second
        Item storage p = c ? first : second; //~ points-to: p -> first, second
        p.a = 3;
    }

    function viaNestedList(uint256 v) external { //~ writes: second
        Item storage p = second;
        p.list.push(v);
    }

    // Re-pointing a pointer does not write storage
    function repointOnly() external view returns (uint256) { //~ writes:
        Item storage p = first;
        p = second;
        return p.a + unrelated;
    }

    function readThroughPointer() external view returns (uint256) { //~ writes:
        //~| reads: items
        Item storage p = items[0];
        return p.a;
    }
}
