// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

interface IHook {
    function hook() external;
}

library Notifier {
    event Notified(uint256 v);

    struct Box {
        uint256 v;
        address hook;
    }

    function notify(Box storage b, uint256 v) internal {
        b.v = v;
        emit Notified(v);
        IHook(b.hook).hook();
    }

    function notifyPublic(Box storage b, uint256 v) public {
        b.v = v;
        emit Notified(v);
        IHook(b.hook).hook();
    }
}

contract Vault {
    using Notifier for Notifier.Box;

    Notifier.Box box;
    Notifier.Box boxPublic;

    function notify(uint256 v) external { //~ writes: box
        box.notify(v);
    }

    function notifyPublic(uint256 v) external { //~ writes: boxPublic
        boxPublic.notifyPublic(v);
    }
}
