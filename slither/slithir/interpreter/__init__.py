"""A SlithIR interpreter.

`Interpreter` executes the SlithIR of Solidity and Vyper contracts with an EVM-faithful state:
storage words laid out like the compiler does, ABI-encoded calldata, return data, logs and revert
data. With `ssa=True` it executes the SSA form (node.irs_ssa and block arguments) instead.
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
