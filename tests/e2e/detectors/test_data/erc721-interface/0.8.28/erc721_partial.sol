pragma solidity 0.8.28;

// An ERC721 without transferFrom and approve: ownerOf must still return an address
abstract contract PartialToken {
    function ownerOf(uint256 tokenId) external view virtual returns (uint256);
    function safeTransferFrom(address from, address to, uint256 tokenId) external virtual;
}

abstract contract PartialTokenGood {
    function ownerOf(uint256 tokenId) external view virtual returns (address);
    function safeTransferFrom(address from, address to, uint256 tokenId) external virtual;
}
