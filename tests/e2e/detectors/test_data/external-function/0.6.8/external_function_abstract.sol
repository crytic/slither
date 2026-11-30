pragma solidity 0.6.8;

// Nothing here inherits Util: the contracts that will may call setV internally.
abstract contract Util {
    uint256 internal v;

    function setV(uint256[] memory a) public virtual {
        v = a.length;
    }
}

abstract contract Base {
    uint256 internal u;

    function setU(uint256[] memory a) public virtual {
        u = a.length;
    }
}

// Reported: setW and the inherited setU are never called internally.
contract Concrete is Base {
    uint256 internal w;

    function setW(uint256[] memory a) public {
        w = a.length;
    }
}
