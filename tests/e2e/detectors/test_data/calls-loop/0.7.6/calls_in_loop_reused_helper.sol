contract C{

    uint256 total;

    function bad(address payable[] memory receivers) external {
        bad_internal(msg.sender);
        for (uint256 i = 0; i < receivers.length; i++) {
            bad_internal(receivers[i]);
        }
    }

    function bad_internal(address payable a) internal {
        a.transfer(1);
    }

    function good(address payable[] memory receivers) external {
        good_internal(msg.sender);
        for (uint256 i = 0; i < receivers.length; i++) {
            total += 1;
        }
    }

    function good_internal(address payable a) internal {
        a.transfer(1);
    }
}
