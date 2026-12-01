// Namespaces whose locations are keccak256 expressions (diamond storage, EIP-1967): the constants fold, as the
// storage-pointer analysis folds them, so the two namespaces are different slots. Counting
// calls in the stats namespace after the payment is no write of the balances it read
pragma solidity 0.8.28;

contract Namespaced {
    struct Balances {
        mapping(address => uint256) amounts;
    }

    struct Stats {
        uint256 withdrawals;
    }

    // Diamond storage, and an EIP-1967-style slot
    bytes32 constant BALANCES = keccak256("vault.balances");
    bytes32 constant STATS = bytes32(uint256(keccak256("vault.stats")) - 1);

    function _balances() private pure returns (Balances storage $) {
        bytes32 location = BALANCES;
        assembly {
            $.slot := location
        }
    }

    function _stats() private pure returns (Stats storage $) {
        bytes32 location = STATS;
        assembly {
            $.slot := location
        }
    }

    function withdraw() external {
        Balances storage b = _balances();
        uint256 amount = b.amounts[msg.sender];
        b.amounts[msg.sender] = 0;
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        _stats().withdrawals = amount;
    }

    function deposit() external payable {
        _balances().amounts[msg.sender] += msg.value;
    }
}
