from eth_typing import HexStr
from eth_typing.evm import ChecksumAddress
from eth_utils import to_int, to_text, to_checksum_address
from web3 import Web3
from web3.types import BlockIdentifier


def get_offset_value(hex_bytes: bytes, offset: int, size: int) -> bytes:
    """
    Trims slot data to only contain the target variable's.
    Args:
        hex_bytes (HexBytes): String representation of type
        offset (int): The size (in bits) of other variables that share the same slot.
        size (int): The size (in bits) of the target variable.
    Returns:
        (bytes): The target variable's trimmed data.
    """
    size = int(size / 8)
    offset = int(offset / 8)
    if offset == 0:
        value = hex_bytes[-size:]
    else:
        start = size + offset
        value = hex_bytes[-start:-offset]
    return value


def coerce_int(value: int | str | bytes) -> int:
    """Converts an int, a 0x-prefixed hex string or big-endian bytes to an int."""
    if isinstance(value, str) and value.startswith("0x"):
        return to_int(hexstr=HexStr(value))
    return to_int(value)


def coerce_type(solidity_type: str, value: int | str | bytes) -> int | bool | str | ChecksumAddress:
    """
    Converts input to the indicated type.
    Args:
        solidity_type (str): String representation of type.
        value (bytes): The value to be converted.
    Returns:
        (Union[int, bool, str, ChecksumAddress, hex]): The type representation of the value.
    """
    if "int" in solidity_type:
        return coerce_int(value)
    if "bool" in solidity_type:
        return bool(to_int(value))
    if "string" in solidity_type and isinstance(value, bytes):
        # length * 2 is stored in lower end bits
        # TODO handle bytes and strings greater than 32 bytes
        length = int(int.from_bytes(value[-2:], "big") / 2)
        return to_text(value[:length])

    if "address" in solidity_type:
        if not isinstance(value, (str, bytes)):
            raise TypeError
        return to_checksum_address(value)

    if not isinstance(value, bytes):
        raise TypeError
    return value.hex()


def get_storage_data(
    web3: Web3, checksum_address: ChecksumAddress, slot: bytes, block: BlockIdentifier
) -> bytes:
    """
    Retrieves the storage data from the blockchain at target address and slot.
    Args:
        web3: Web3 instance provider.
        checksum_address (ChecksumAddress): The address to query.
        slot (bytes): The slot to retrieve data from.
        block (optional int|str): The block number to retrieve data from
    Returns:
        (HexBytes): The slot's storage data.
    """
    position = int.from_bytes(slot, byteorder="big")
    return bytes(web3.eth.get_storage_at(checksum_address, position, block)).rjust(
        32, bytes(1)
    )  # pad to 32 bytes
