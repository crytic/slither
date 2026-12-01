"""ABI encoding of interpreter values (calldata, return data, events, errors)."""

from collections.abc import Sequence

from eth_abi.abi import decode, encode
from eth_abi.exceptions import DecodingError
from eth_utils.crypto import keccak

from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.errors import Panic, PanicCodes, Revert, Unsupported
from slither.slithir.interpreter.memory import FREE_MEMORY_START, MEMORY_POINTER_LIMIT
from slither.slithir.interpreter.types import (
    bytes_n,
    enum_of,
    fixed_length,
    flag_limit,
    int_info,
    is_address,
    is_bool,
    is_dynamic_bytes,
    is_flag,
    is_string,
    struct_members,
    struct_of,
    unalias,
)
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    FunctionValue,
    StructValue,
    Value,
)

AbiValue = int | bool | bytes | str | list["AbiValue"] | tuple["AbiValue", ...]

# What eth_abi raises on malformed data (an OverflowError for lengths past any memory size)
MALFORMED_DATA = (DecodingError, OverflowError)


def _scalar_abi_type(t: Type) -> str | None:
    """The ABI type of a value type, None for other types."""
    if enum_of(t) is not None:
        return "uint256" if is_flag(t) else "uint8"
    info = int_info(t)
    if info is not None:
        return f"{'int' if info[1] else 'uint'}{info[0]}"
    size = bytes_n(t)
    if size is not None:
        return f"bytes{size}"
    if is_address(t) or is_bool(t):
        return "address" if is_address(t) else "bool"
    if isinstance(t, FunctionType) and t.is_external:
        # an address followed by a selector
        return "bytes24"
    return None


def abi_type(t: Type, signature: bool = False) -> str:
    """The canonical ABI type; with `signature` False, strings are encoded as raw bytes."""
    t = unalias(t)
    if signature and isinstance(t, FunctionType) and t.is_external:
        return "function"
    scalar = _scalar_abi_type(t)
    if scalar is not None:
        return scalar
    if is_dynamic_bytes(t):
        return "string" if signature and is_string(t) else "bytes"
    if isinstance(t, ArrayType):
        length = fixed_length(t)
        suffix = f"[{length}]" if length is not None else "[]"
        return abi_type(t.type, signature) + suffix
    struct = struct_of(t)
    if struct is None:
        raise Unsupported(f"no ABI type for {t}")
    members = [abi_type(_member_type(m), signature) for _, m in struct_members(struct)]
    return "(" + ",".join(members) + ")"


def _member_type(t: Type) -> Type:
    if isinstance(t, MappingType):
        raise Unsupported("struct with mappings or untyped members cannot be ABI encoded")
    return t


def to_abi(value: Value, t: Type) -> AbiValue:
    """Convert a memory value into the Python value eth_abi expects."""
    t = unalias(t)
    if isinstance(value, int) and not isinstance(value, bool) and is_address(t):
        return value.to_bytes(20, "big")
    if isinstance(value, int | bytes):
        return value
    if isinstance(value, FunctionValue) and value.is_external:
        return external_function_bytes(value)
    if isinstance(value, BytesValue):
        return bytes(value.data)
    if isinstance(value, ArrayValue) and isinstance(t, ArrayType):
        return [to_abi(item, t.type) for item in value.items]
    struct = struct_of(t)
    if isinstance(value, StructValue) and struct is not None:
        members = struct_members(struct)
        return tuple(to_abi(value.fields[name], _member_type(t)) for name, t in members)
    raise Unsupported(f"cannot ABI encode {value!r} as {t}")


def from_abi(value: object, t: Type) -> Value:
    """Convert a value decoded by eth_abi back into an interpreter memory value."""
    t = unalias(t)
    if isinstance(value, int):
        return _decoded_integer(value, t)
    if isinstance(value, str) and is_address(t):
        return int(value, 16)
    if isinstance(value, bytes):
        return _decoded_bytes(value, t)
    if isinstance(value, list | tuple) and isinstance(t, ArrayType):
        return ArrayValue(t.type, [from_abi(item, t.type) for item in value])
    struct = struct_of(t)
    if isinstance(value, tuple) and struct is not None:
        fields: dict[str, Value] = {
            name: from_abi(item, _member_type(member_type))
            for (name, member_type), item in zip(struct_members(struct), value, strict=True)
        }
        return StructValue(t, fields)
    raise Unsupported(f"cannot decode {value!r} as {t}")


def _decoded_integer(value: int, t: Type) -> int:
    """A decoded integer; an enum out of its range reverts without data, as the ABI decoders
    of solc and Vyper do."""
    enum = enum_of(t)
    if enum is None or isinstance(value, bool):
        return value
    limit = flag_limit(t) if is_flag(t) else len(enum.values)
    if value >= limit:
        raise Revert(b"", f"{value} is out of the range of {enum.name}")
    return value


def _decoded_bytes(value: bytes, t: Type) -> Value:
    if isinstance(t, FunctionType):
        return external_function_value(value)
    return BytesValue(value, is_string(t)) if is_dynamic_bytes(t) else value


def external_function_bytes(value: FunctionValue) -> bytes:
    """The 24 bytes of an external function: its address, then its selector."""
    address = value.address or 0
    return address.to_bytes(20, "big") + (value.selector or bytes(4))


def external_function_value(data: bytes) -> FunctionValue:
    return FunctionValue(None, int.from_bytes(data[:20], "big"), bytes(data[20:24]))


def abi_encode(values: Sequence[Value], types: Sequence[Type]) -> bytes:
    abi_types = [abi_type(t) for t in types]
    return encode(abi_types, [to_abi(v, t) for v, t in zip(values, types, strict=True)])


def abi_decode(
    data: bytes,
    types: Sequence[Type],
    coder_v1: bool = False,
    check_enums: bool = True,
    *,
    allocates: bool = False,
) -> list[Value]:
    """Decode `data`; malformed data reverts without data, as the decoder of solc does.

    solc's ABI coder v1 (`pragma abicoder v1`, the default before 0.8.0) does not validate
    value types: it cleans them (see _cleaned_v1). `check_enums` False is v1's getters, which
    take an enum key as it is. `allocates` is a decode into memory by solc's ABI coder v2,
    which allocates each dynamic array before it checks that the data holds it.
    """
    abi_types = [_raw_abi_type(t) if coder_v1 else abi_type(t) for t in types]
    _check_tuple(data, list(types), 0, allocates and not coder_v1)
    try:
        decoded = decode(abi_types, data, strict=False)
    except MALFORMED_DATA as error:
        raise Revert(b"", f"malformed ABI data ({error})") from error
    if coder_v1:
        return [_cleaned_v1(v, t, check_enums) for v, t in zip(decoded, types, strict=True)]
    return [from_abi(v, t) for v, t in zip(decoded, types, strict=True)]


# Bounds of the dynamic data: eth_abi, lenient about padding as solc is, also accepts a length
# that runs past the end of the data, which solc's decoders reject


def is_dynamic(t: Type) -> bool:
    t = unalias(t)
    if is_dynamic_bytes(t):
        return True
    if isinstance(t, ArrayType):
        return fixed_length(t) is None or is_dynamic(t.type)
    struct = struct_of(t)
    return struct is not None and any(is_dynamic(m) for _, m in struct_members(struct))


def static_size(t: Type) -> int:
    t = unalias(t)
    if isinstance(t, ArrayType):
        return (fixed_length(t) or 0) * static_size(t.type)
    struct = struct_of(t)
    if struct is not None:
        return sum(static_size(m) for _, m in struct_members(struct))
    return 32


def _word(data: bytes, at: int) -> int:
    if at + 32 > len(data):
        raise Revert(b"", f"ABI data too short: a word at {at} of {len(data)} bytes")
    return int.from_bytes(data[at : at + 32], "big")


def _check_tuple(data: bytes, types: list[Type], start: int, allocates: bool) -> None:
    """The heads of `types` start at `start`; each dynamic one points into the data."""
    if start + sum(32 if is_dynamic(t) else static_size(t) for t in types) > len(data):
        raise Revert(b"", "ABI data too short for its static part")
    offset = start
    for t in types:
        if is_dynamic(t):
            _check_value(data, t, start + _word(data, offset), allocates)
            offset += 32
        else:
            offset += static_size(t)


def _check_allocation(length: int, size: int) -> None:
    """solc allocates a decoded dynamic array (its length word, then `size` bytes) before it
    checks that the data holds it; the free memory pointer is taken to be at its start."""
    if length > MEMORY_POINTER_LIMIT or FREE_MEMORY_START + 32 + size > MEMORY_POINTER_LIMIT:
        raise Panic(PanicCodes.ALLOCATION)


def _check_value(data: bytes, t: Type, at: int, allocates: bool) -> None:
    t = unalias(t)
    if is_dynamic_bytes(t):
        length = _word(data, at)
        if allocates:
            _check_allocation(length, (length + 31) // 32 * 32)
        if at + 32 + length > len(data):
            raise Revert(b"", "ABI bytes run past the end of the data")
        return
    struct = struct_of(t)
    if struct is not None:
        _check_tuple(data, [m for _, m in struct_members(struct)], at, allocates)
        return
    if not isinstance(t, ArrayType):
        return
    length = fixed_length(t)
    base = at
    if length is None:
        length, base = _word(data, at), at + 32
        if allocates:
            # A memory array holds a word per element: the value or a pointer
            _check_allocation(length, length * 32)
    element = 32 if is_dynamic(t.type) else static_size(t.type)
    if base + length * element > len(data):
        raise Revert(b"", "ABI array runs past the end of the data")
    _check_tuple(data, [t.type] * length, base, allocates)


def is_word(t: Type) -> bool:
    """A value type decoded from one 32-byte word."""
    return (
        int_info(t) is not None
        or enum_of(t) is not None
        or is_bool(t)
        or is_address(t)
        or bytes_n(t) is not None
        or isinstance(t, FunctionType)
    )


def _raw_abi_type(t: Type) -> str:
    """The ABI type that reads the words of `t` as they are: uint256 for numbers, booleans,
    addresses and enums, bytes32 for fixed bytes and external functions."""
    t = unalias(t)
    if is_word(t):
        return "bytes32" if bytes_n(t) is not None or isinstance(t, FunctionType) else "uint256"
    if isinstance(t, ArrayType) and not is_dynamic_bytes(t):
        length = fixed_length(t)
        return _raw_abi_type(t.type) + (f"[{length}]" if length is not None else "[]")
    return abi_type(t)


def _cleaned_v1(value: object, t: Type, check_enums: bool) -> Value:
    """A value decoded by ABI coder v1: integers are truncated (sign extended when signed),
    booleans are their word being non zero, addresses and fixed bytes keep their bytes, and an
    enum out of range is a panic (an invalid opcode before 0.8.0)."""
    t = unalias(t)
    enum = enum_of(t)
    if isinstance(value, int) and enum is not None:
        limit = flag_limit(t) if is_flag(t) else len(enum.values)
        if check_enums and value >= limit:
            raise Panic(PanicCodes.ENUM_CONVERSION)
        return value & 0xFF if not check_enums else value
    if isinstance(value, int) and is_bool(t):
        return value != 0
    if isinstance(value, int) and is_address(t):
        return value & ((1 << 160) - 1)
    info = int_info(t)
    if isinstance(value, int) and info is not None:
        bits, signed = info
        value &= (1 << bits) - 1
        return value - (1 << bits) if signed and value >> (bits - 1) else value
    if isinstance(value, bytes) and isinstance(t, FunctionType):
        return external_function_value(value[:24])
    size = bytes_n(t)
    if isinstance(value, bytes) and size is not None:
        return value[:size]
    if isinstance(value, list | tuple) and isinstance(t, ArrayType):
        return ArrayValue(t.type, [_cleaned_v1(item, t.type, check_enums) for item in value])
    return from_abi(value, t)


def signature(name: str, types: Sequence[Type]) -> str:
    return f"{name}({','.join(abi_type(t, signature=True) for t in types)})"


def selector_of(name: str, types: Sequence[Type]) -> bytes:
    return keccak(text=signature(name, types))[:4]


def _packed_value(value: Value, t: Type) -> bytes:
    t = unalias(t)
    if is_bool(t):
        return bytes([int(bool(value))])
    if isinstance(value, bytes):
        return value
    if isinstance(value, BytesValue):
        return bytes(value.data)
    if isinstance(value, int):
        if is_address(t):
            return value.to_bytes(20, "big")
        info = int_info(t) or (256, False)
        return (value % (1 << info[0])).to_bytes(info[0] // 8, "big")
    raise Unsupported(f"cannot pack {value!r} as {t}")


def encode_packed(values: Sequence[Value], types: Sequence[Type]) -> bytes:
    """`abi.encodePacked`: no padding for top-level values, arrays padded per element."""
    out = b""
    for value, t in zip(values, types, strict=True):
        t = unalias(t)
        if isinstance(t, ArrayType) and isinstance(value, ArrayValue):
            out += b"".join(abi_encode([item], [t.type]) for item in value.items)
        else:
            out += _packed_value(value, t)
    return out


def _in_place(value: Value, t: Type) -> bytes:
    """In-place encoding used to hash indexed event arguments of reference type."""
    t = unalias(t)
    if is_dynamic_bytes(t):
        data = bytes(value.data) if isinstance(value, BytesValue) else b""
        return data.ljust((len(data) + 31) // 32 * 32, b"\0")
    if isinstance(t, ArrayType) and isinstance(value, ArrayValue):
        return b"".join(_in_place(item, t.type) for item in value.items)
    struct = struct_of(t)
    if struct is not None and isinstance(value, StructValue):
        return b"".join(
            _in_place(value.fields[name], _member_type(t)) for name, t in struct_members(struct)
        )
    return abi_encode([value], [t])


def event_topic(value: Value, t: Type) -> bytes:
    """The topic of an indexed event argument."""
    t = unalias(t)
    if is_dynamic_bytes(t):
        return keccak(bytes(value.data) if isinstance(value, BytesValue) else b"")
    if isinstance(t, ArrayType) or struct_of(t) is not None:
        return keccak(_in_place(value, t))
    return abi_encode([value], [t])


def calldata_offsets(
    params: Sequence[object], types: Sequence[Type], data: bytes
) -> dict[object, int]:
    """Where the calldata parameters of a called function are in the calldata (`data`, selector
    included), as assembly sees them: the offset of the items of a dynamic array or `bytes`,
    the offset of other values."""
    offsets: dict[object, int] = {}
    head = 4
    for param, t in zip(params, types, strict=True):
        if getattr(param, "location", None) == "calldata" and not is_word(t):
            offsets[param] = _calldata_offset(data, unalias(t), head)
        head += 32 if is_dynamic(t) else static_size(t)
    return offsets


def _calldata_offset(data: bytes, t: Type, head: int) -> int:
    if not is_dynamic(t):
        return head
    start = 4 + _word(data, head)
    has_length = is_dynamic_bytes(t) or (isinstance(t, ArrayType) and fixed_length(t) is None)
    return start + 32 if has_length else start
