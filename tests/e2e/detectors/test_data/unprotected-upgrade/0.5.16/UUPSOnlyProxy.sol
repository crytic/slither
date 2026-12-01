import "./Initializable.sol";
import "./OnlyProxy.sol";

// crytic/slither#1646: upgradeTo can only run through the proxy, so the implementation
// cannot be destroyed through it even if initialize is unprotected
contract UUPSOnlyProxy is Initializable, OnlyProxy{
    address owner;

    function initialize() external initializer {
        owner = msg.sender;
    }

    function upgradeTo(address impl) external onlyProxy {
        require(msg.sender == owner);
        (bool ok, ) = impl.delegatecall("");
        require(ok);
    }
}
