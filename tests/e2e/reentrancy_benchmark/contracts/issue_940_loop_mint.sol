// crytic/slither#940 (Hashmasks): the supply check is stale once _safeMint calls back, in a later iteration
// @benchmark-solc 0.8.28
// @benchmark-class loop
// @benchmark-expect reentrancy-no-eth Masks.mintNFT supply
pragma solidity 0.8.28;

interface IERC721Receiver {
    function onERC721Received(address, address, uint256, bytes calldata) external returns (bytes4);
}

contract Masks {
    uint256 public constant MAX_SUPPLY = 16384;
    uint256 private supply;
    mapping(uint256 => address) private owners;

    function totalSupply() public view returns (uint256) {
        return supply;
    }

    function mintNFT(uint256 count) public payable {
        require(totalSupply() < MAX_SUPPLY, "Sale has already ended");
        require(totalSupply() + count <= MAX_SUPPLY, "Exceeds MAX_SUPPLY");
        for (uint256 i = 0; i < count; i++) {
            uint256 mintIndex = totalSupply();
            _safeMint(msg.sender, mintIndex);
        }
    }

    function _safeMint(address to, uint256 id) internal {
        owners[id] = to;
        supply += 1;
        if (to.code.length > 0) {
            IERC721Receiver(to).onERC721Received(msg.sender, address(0), id, "");
        }
    }
}
