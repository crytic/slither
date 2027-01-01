contract C{

    mapping (address => uint256) balances;
    uint256 total;

    function bad(address[] memory receivers) public payable {
        bad_internal(msg.sender);
        for (uint256 i = 0; i < receivers.length; i++) {
            bad_internal(receivers[i]);
        }
    }

    function bad_internal(address a) internal {
        balances[a] += msg.value;
    }

    function bad2(address[] memory receivers) public payable {
        bad2_internal(receivers);
        for (uint256 i = 0; i < receivers.length; i++) {
            bad2_internal(receivers);
        }
    }

    function bad2_internal(address[] memory receivers) internal {
        for (uint256 i = 0; i < receivers.length; i++) {
            total += 1;
        }
        balances[msg.sender] += msg.value;
    }

    function good(address[] memory receivers) public payable {
        good_internal(msg.sender);
        for (uint256 i = 0; i < receivers.length; i++) {
            total += 1;
        }
        good_internal(msg.sender);
    }

    function good_internal(address a) internal {
        balances[a] += msg.value;
    }
}
