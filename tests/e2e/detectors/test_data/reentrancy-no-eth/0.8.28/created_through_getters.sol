// Aave test setups (TestnetProcedures.initTestEnvironment): the tokens come from a listing
// payload the test creates, whose immutable getters return tokens its constructor
// created, through a struct of addresses; minting them runs the test token's code, which
// calls nothing back. SetSetup's payload tokens can be replaced by anyone
pragma solidity 0.8.28;

contract Token {
    mapping(address => uint256) public balanceOf;

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
    }
}

contract Listing {
    address public immutable USDX;

    constructor() {
        USDX = address(new Token());
    }
}

contract OpenListing {
    address public USDX;

    constructor() {
        USDX = address(new Token());
    }

    function setUsdx(address usdx) external {
        USDX = usdx;
    }
}

contract Setup {
    struct TokenList {
        address usdx;
    }

    TokenList tokenList;
    Token usdx;
    uint256 minted;

    function deploy() internal returns (TokenList memory list) {
        Listing listing = new Listing();
        list.usdx = listing.USDX();
    }

    function init(address[] calldata users) external {
        tokenList = deploy();
        usdx = Token(tokenList.usdx);
        for (uint256 i = 0; i < users.length; i++) {
            uint256 before = minted;
            usdx.mint(users[i], 1);
            minted = before + 1;
        }
    }
}

contract SetSetup {
    OpenListing listing;
    Token usdx;
    uint256 minted;

    function init(address[] calldata users) external {
        listing = new OpenListing();
        usdx = Token(listing.USDX());
        for (uint256 i = 0; i < users.length; i++) {
            uint256 before = minted;
            usdx.mint(users[i], 1);
            minted = before + 1;
        }
    }
}
