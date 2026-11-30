// Aave test setups (forge-std stdstore in TestnetProcedures.initTestEnvironment): each
// iteration sets the builder's fields and then reads them, so what it read before the
// next iteration's call is what it wrote itself; Tally reads a total another function
// changes and writes it back after a call
pragma solidity 0.8.28;

interface IToken {
    function mint(address to) external;
}

contract Setup {
    struct Builder {
        address target;
        bytes4 sig;
    }

    Builder builder;
    mapping(address => uint256) found;
    IToken token;

    function init(address[] calldata users) external {
        for (uint256 i = 0; i < users.length; i++) {
            token.mint(users[i]);
            builder.target = address(token);
            builder.sig = 0x70a08231;
            address target = builder.target;
            found[target] = uint256(uint32(builder.sig));
        }
    }

    function reset() external {
        builder.target = address(0);
    }
}

contract Tally {
    uint256 total;
    IToken token;

    function init(address[] calldata users) external {
        for (uint256 i = 0; i < users.length; i++) {
            token.mint(users[i]);
            uint256 seen = total;
            token.mint(users[i]);
            total = seen * 2;
        }
    }

    function reset() external {
        total = 0;
    }
}
