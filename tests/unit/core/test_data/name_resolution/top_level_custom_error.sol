interface IWhitelist {}

error NotWhitelisted(IWhitelist whitelist, address account);

contract C {
    function revertWithError(IWhitelist whitelist) external view {
        revert NotWhitelisted(whitelist, msg.sender);
    }

    function requireWithError(IWhitelist whitelist) external view {
        require(false, NotWhitelisted(whitelist, msg.sender));
    }
}
