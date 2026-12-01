// SAILFISH false positives (Oraclize users: KrakenPriceTicker, E93, UET): the resolver is
// only ever set to fixed addresses and the oracle only to what the resolver returns, so
// rewriting them after a call changes nothing (the resolver is picked by the code at fixed
// addresses, Oraclize's network selection); Settable lets anyone set the oracle
pragma solidity 0.8.28;

interface IResolver {
    function getAddress() external returns (address);
}

interface IOracle {
    function getPrice(string memory source) external returns (uint256);
    function query(string memory source) external payable returns (bytes32);
}

contract UsingOracle {
    IResolver resolver;
    IOracle oracle;
    bytes32 lastQuery;

    modifier oracleAPI() {
        if (address(resolver) == address(0)) {
            setNetwork();
        }
        oracle = IOracle(resolver.getAddress());
        _;
    }

    function setNetwork() internal {
        if (codeSize(0x1d3B2638a7cC9f2CB3D298A3DA7a90B67E5506ed) > 0) {
            resolver = IResolver(0x1d3B2638a7cC9f2CB3D298A3DA7a90B67E5506ed);
            return;
        }
        if (codeSize(0xc03A2615D5efaf5F49F60B7BB6583eaec212fdf1) > 0) {
            resolver = IResolver(0xc03A2615D5efaf5F49F60B7BB6583eaec212fdf1);
        }
    }

    function codeSize(address target) internal view returns (uint256 size) {
        assembly {
            size := extcodesize(target)
        }
    }

    function update() external payable oracleAPI {
        uint256 price = oracle.getPrice("URL");
        require(price <= address(this).balance);
        lastQuery = oracle.query{value: price}("URL");
    }
}

contract Settable {
    IOracle oracle;
    bytes32 lastQuery;

    function setOracle(IOracle o) external {
        oracle = o;
    }

    function update() external payable {
        uint256 price = oracle.getPrice("URL");
        require(price <= address(this).balance);
        oracle = IOracle(address(oracle));
        lastQuery = oracle.query{value: price}("URL");
    }
}
