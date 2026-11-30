pragma solidity 0.4.25;

// Abstract (hook is not implemented) and inherited by nothing here.
contract Util {
    uint256 internal v;

    function setV(uint256[] a) public {
        v = a.length;
    }

    function hook() internal;
}

// Reported: setW is never called internally.
contract Concrete {
    uint256 internal w;

    function setW(uint256[] a) public {
        w = a.length;
    }
}
