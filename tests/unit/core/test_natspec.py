"""NatSpec comments of declarations (crytic/slither#1916)"""

from slither.core.declarations.natspec import parse_natspec

SOURCE = """
pragma solidity 0.8.28;

/// @title Vault
/// @author Alice
contract Vault {
    /// @notice The owner
    /// @custom:security write-protection="onlyOwner()"
    address public owner;

    /// @notice Emitted on a deposit
    /// @param amount The amount deposited
    event Deposited(uint256 amount);

    /// @dev Raised for a caller that is not the owner
    error NotOwner();

    /// @notice Only the owner
    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    /**
     * @notice Deposits
     * @dev Emits Deposited
     * @param amount The amount
     *   spread on two lines
     * @return total The new total
     */
    function deposit(uint256 amount) external returns (uint256 total) {
        emit Deposited(amount);
        return amount;
    }

    function undocumented() external {}
}
"""


def test_natspec_of_declarations(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        (vault,) = slither.get_contract_from_name("Vault")
        assert vault.natspec is not None
        assert (vault.natspec.title, vault.natspec.author) == ("Vault", "Alice")

        owner = vault.get_state_variable_from_name("owner")
        assert owner is not None and owner.natspec is not None
        assert owner.natspec.notice == "The owner"
        assert owner.natspec.custom == {"security": ['write-protection="onlyOwner()"']}

        (event,) = vault.events_declared
        assert event.natspec is not None
        assert event.natspec.params == {"amount": "The amount deposited"}

        (error,) = vault.custom_errors_declared
        assert (
            error.natspec is not None
            and error.natspec.dev == "Raised for a caller that is not the owner"
        )

        modifier = vault.get_modifier_from_signature("onlyOwner()")
        assert modifier is not None and modifier.natspec is not None
        assert modifier.natspec.notice == "Only the owner"

        deposit = vault.get_function_from_signature("deposit(uint256)")
        assert deposit is not None and deposit.natspec is not None
        assert deposit.natspec.notice == "Deposits"
        assert deposit.natspec.dev == "Emits Deposited"
        assert deposit.natspec.params == {"amount": "The amount spread on two lines"}
        assert deposit.natspec.returns == ["total The new total"]

        undocumented = vault.get_function_from_signature("undocumented()")
        assert undocumented is not None and undocumented.natspec is None


def test_text_before_any_tag_is_the_notice() -> None:
    natspec = parse_natspec("Transfers tokens\n@dev Reverts on failure")
    assert natspec is not None
    assert (natspec.notice, natspec.dev) == ("Transfers tokens", "Reverts on failure")
