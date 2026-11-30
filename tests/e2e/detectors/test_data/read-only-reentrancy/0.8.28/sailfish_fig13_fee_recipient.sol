// SAILFISH Fig. 13 (destructive write, cross-function): during the untrusted transferFrom,
// setItem rewrites the creator, and the fee goes to the address read after the call; the
// recipient also depends on storage another transaction writes (TOD-receiver)
pragma solidity 0.8.28;

interface INft {
    function transferFrom(address from, address to, uint256 id) external;
}

contract Market {
    struct Item {
        address payable creator;
        address nft;
        uint256 fee;
    }

    Item item;

    function buy(uint256 id) external {
        INft(item.nft).transferFrom(msg.sender, item.creator, id);
        item.creator.transfer(item.fee);
    }

    function setItem(address payable creator, address nft) external {
        item.creator = creator;
        item.nft = nft;
    }
}
