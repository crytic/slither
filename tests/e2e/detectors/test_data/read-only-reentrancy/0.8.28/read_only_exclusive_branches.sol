// Aave's PoolAddressesProvider.setPoolImpl: the proxy's implementation() is called only when
// a proxy is registered, and the registry is written only when none is: no path both calls
// and writes, so no view observes a pending write. Registry.update() calls the proxy and
// writes the registry on the same path
pragma solidity 0.8.28;

interface IProxy {
    function implementation() external returns (address);
}

contract Provider {
    address owner;
    mapping(bytes32 => address) addresses;

    constructor() {
        owner = msg.sender;
    }

    function getAddress(bytes32 id) external view returns (address) {
        return addresses[id];
    }

    function setImpl(bytes32 id, address impl) external {
        require(msg.sender == owner);
        address old = currentImpl(id);
        updateImpl(id, impl);
        old;
    }

    function currentImpl(bytes32 id) internal returns (address) {
        address proxy = addresses[id];
        if (proxy == address(0)) {
            return address(0);
        } else {
            return IProxy(proxy).implementation();
        }
    }

    function updateImpl(bytes32 id, address impl) internal {
        address proxy = addresses[id];
        if (proxy == address(0)) {
            addresses[id] = impl;
        }
    }
}

contract Registry {
    address owner;
    mapping(bytes32 => address) addresses;

    constructor() {
        owner = msg.sender;
    }

    function getAddress(bytes32 id) external view returns (address) {
        return addresses[id];
    }

    function update(bytes32 id, address impl) external {
        require(msg.sender == owner);
        address proxy = addresses[id];
        if (proxy != address(0)) {
            IProxy(proxy).implementation();
            addresses[id] = impl;
        }
    }
}
