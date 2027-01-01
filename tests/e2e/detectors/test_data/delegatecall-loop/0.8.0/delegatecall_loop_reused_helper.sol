contract C{

    mapping (address => uint256) balances;

    function addBalance(address a) public payable {
        balances[a] += msg.value;
    }

    function bad(address[] memory receivers) public payable {
        bad_internal(msg.sender);
        for (uint256 i = 0; i < receivers.length; i++) {
            bad_internal(receivers[i]);
        }
    }

    function bad_internal(address a) internal {
        address(this).delegatecall(abi.encodeWithSignature("addBalance(address)", a));
    }

    function good(address[] memory receivers) public payable {
        good_internal(msg.sender);
        for (uint256 i = 0; i < receivers.length; i++) {
            balances[receivers[i]] += 1;
        }
    }

    function good_internal(address a) internal {
        address(this).delegatecall(abi.encodeWithSignature("addBalance(address)", a));
    }
}
