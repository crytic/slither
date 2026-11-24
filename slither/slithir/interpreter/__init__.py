"""A SlithIR interpreter.

`Interpreter` executes the (non-SSA) SlithIR of Solidity contracts with an EVM-faithful state:
storage words laid out like solc does, ABI-encoded calldata, return data, logs and revert data.
"""

from slither.slithir.interpreter.errors import (
    InterpreterError,
    Revert,
    StepLimitExceeded,
    Unsupported,
)
from slither.slithir.interpreter.interpreter import Interpreter
from slither.slithir.interpreter.machine import BlockEnv, Log, TxResult

__all__ = [
    "BlockEnv",
    "Interpreter",
    "InterpreterError",
    "Log",
    "Revert",
    "StepLimitExceeded",
    "TxResult",
    "Unsupported",
]
