"""Run solc bytecode in revm (through pyrevm) with the interpreter's block environment."""

import os
import re
import sys
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from slither.slithir.interpreter.machine import BlockEnv, Log, TxResult

if TYPE_CHECKING:
    from pyrevm import Log as RevmLog

Action = Callable[[], bytes | str]

_REVERT = re.compile(r"Revert \{ gas_used: \d+, output: 0x([0-9a-fA-F]*) \}")
_HALT = re.compile(r"Halt \{ reason: (\w+)")
_SSTORE_KEY = re.compile(r'"stack":\[([^\]]*)\][^\n]*"opName":"SSTORE"')

GAS_LIMIT = 30_000_000


class EvmUnavailable(Exception):
    """pyrevm is not installed."""


class EvmError(Exception):
    """revm refused to run a transaction: a fault of the harness, not of the program."""


@dataclass(frozen=True)
class EvmOutcome:
    result: TxResult
    halt_reason: str | None


def _hex_address(address: int) -> str:
    return "0x" + address.to_bytes(20, "big").hex()


@contextmanager
def _captured_stdout() -> Generator[list[str]]:
    """revm's tracer prints EIP-3155 JSON lines on the process stdout."""
    lines: list[str] = []
    sys.stdout.flush()
    saved = os.dup(1)
    with tempfile.TemporaryFile() as sink:
        os.dup2(sink.fileno(), 1)
        try:
            yield lines
        finally:
            sys.stdout.flush()
            os.dup2(saved, 1)
            os.close(saved)
            sink.seek(0)
            lines.extend(sink.read().decode(errors="replace").splitlines())


class EvmBackend:
    """A revm instance; `trace` records the keys of every SSTORE to compare storage."""

    def __init__(self, block: BlockEnv, trace: bool = True, spec: str = "CANCUN") -> None:
        try:
            from pyrevm import EVM, BlockEnv as RevmBlock, CfgEnv, Env
        except ImportError as error:
            raise EvmUnavailable("install pyrevm to run the differential fuzzer") from error
        revm_block = RevmBlock(
            number=block.number,
            coinbase=_hex_address(block.coinbase),
            timestamp=block.timestamp,
            prevrandao=block.prevrandao.to_bytes(32, "big"),
            basefee=block.base_fee,
            gas_limit=block.gas_limit,
        )
        env = Env(cfg=CfgEnv(chain_id=block.chain_id), block=revm_block)
        self.evm = EVM(env=env, tracing=trace, spec_id=spec)
        self.trace = trace
        self.stored_slots: set[int] = set()

    def set_balance(self, address: int, balance: int) -> None:
        self.evm.set_balance(_hex_address(address), balance)

    def nonce(self, address: int) -> int:
        return int(self.evm.basic(_hex_address(address)).nonce)

    def storage(self, address: int, slot: int) -> int:
        return int(self.evm.storage(_hex_address(address), slot))

    def _record(self, lines: list[str]) -> None:
        for match in _SSTORE_KEY.finditer("\n".join(lines)):
            stack = [item.strip('"') for item in match.group(1).split(",") if item]
            if stack:
                self.stored_slots.add(int(stack[-1], 16))

    def _run(self, action: Action) -> tuple[EvmOutcome, bytes | str]:
        with _captured_stdout() as lines:
            try:
                output = action()
                failure = None
            except RuntimeError as error:
                output = b""
                failure = str(error)
        # Each call is a transaction, at whose end EIP-1153 clears the transient storage (pyrevm
        # keeps it from one call to the next)
        self.evm.reset_transient_storage()
        if self.trace:
            self._record(lines)
        if failure is None:
            result = self.evm.result
            logs = tuple(_convert_log(log) for log in (result.logs if result else []))
            return EvmOutcome(TxResult(True, b"", logs), None), output
        revert = _REVERT.search(failure)
        if revert:
            return EvmOutcome(TxResult(False, bytes.fromhex(revert.group(1)), ()), None), b""
        halt = _HALT.search(failure)
        if halt is None:
            raise EvmError(failure)
        return EvmOutcome(TxResult(False, b"", ()), halt.group(1)), b""

    def deploy(self, sender: int, code: bytes, value: int = 0) -> tuple[EvmOutcome, int | None]:
        outcome, address = self._run(
            lambda: self.evm.deploy(_hex_address(sender), code, value=value, gas=GAS_LIMIT)
        )
        if not outcome.result.success or not isinstance(address, str):
            return outcome, None
        return outcome, int(address, 16)

    def transact(self, sender: int, to: int, data: bytes, value: int = 0) -> EvmOutcome:
        outcome, output = self._run(
            lambda: self.evm.message_call(
                _hex_address(sender), _hex_address(to), data, value=value, gas=GAS_LIMIT
            )
        )
        if not outcome.result.success or not isinstance(output, bytes):
            return outcome
        return EvmOutcome(TxResult(True, output, outcome.result.logs), None)


def _convert_log(log: "RevmLog") -> Log:
    topics, data = log.data
    return Log(int(log.address, 16), tuple(bytes(t) for t in topics), bytes(data))
