"""Exceptions raised while interpreting SlithIR."""

PANIC_SELECTOR = bytes.fromhex("4e487b71")
ERROR_SELECTOR = bytes.fromhex("08c379a0")


class InterpreterError(Exception):
    """The interpreter reached a state that the IR should never produce."""


class Unsupported(InterpreterError):
    """The program uses a feature that the interpreter does not model."""


class SSAError(InterpreterError):
    """The SSA form disagrees with the execution (a version without definition, or stale)."""


class StepLimitExceeded(InterpreterError):
    """The execution ran more operations than allowed (likely a non-terminating loop)."""


class SelfDestructed(Exception):
    """`selfdestruct` stopped the execution of the current call successfully."""


class Revert(Exception):
    """EVM-level revert carrying the returned error data."""

    def __init__(self, data: bytes = b"", reason: str = "revert") -> None:
        super().__init__(f"{reason}: 0x{data.hex()}")
        self.data = data
        self.reason = reason


class StackOverflow(Revert):
    """The calls running surely take more than the 1024 words of the EVM stack."""

    def __init__(self) -> None:
        super().__init__(b"", "stack overflow")


class Panic(Exception):
    """A Solidity panic (Panic(uint256) since 0.8.0, `invalid` before)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"panic 0x{code:02x}")
        self.code = code


def panic_data(code: int) -> bytes:
    return PANIC_SELECTOR + code.to_bytes(32, "big")


def error_string_data(message: bytes) -> bytes:
    from eth_abi.abi import encode

    return ERROR_SELECTOR + encode(["bytes"], [message])


class PanicCodes:
    ASSERT = 0x01
    OVERFLOW = 0x11
    DIVISION_BY_ZERO = 0x12
    ENUM_CONVERSION = 0x21
    STORAGE_ENCODING = 0x22
    POP_EMPTY = 0x31
    OUT_OF_BOUNDS = 0x32
    ALLOCATION = 0x41
    ZERO_FUNCTION = 0x51


class YulReturn(Exception):
    """`return(p, n)` in inline assembly ended the message call successfully with `data`."""

    def __init__(self, data: bytes) -> None:
        super().__init__(f"return: 0x{data.hex()}")
        self.data = data
