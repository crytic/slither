import "./Initializable.sol";

contract BuggyCallcode is Initializable{
    address owner;

    function initialize() external initializer{
        require(owner == address(0));
        owner = msg.sender;
    }
    function upgrade(address target, bytes data) external{
        require(msg.sender == owner);
        require(target.callcode(data));
    }
}
