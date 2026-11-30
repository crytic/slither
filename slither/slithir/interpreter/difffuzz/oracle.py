"""The SlithIR interpreter as a soundness oracle for Slither's analyses.

An oracle is an interpreter that checks, while it runs a program, that every concrete fact it
observes (a value, a flow, a reached node, a stale read) is covered by what an analysis claims.
`check_contract` deploys a contract in an oracle and sends it transactions; `check_file`,
`check_generated` and `check_semantic_test` give it programs from the generators and corpora.
"""

import random
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from eth_abi.abi import encode

from slither.core.declarations.contract import Contract
from slither.slithir.interpreter.abi import abi_type
from slither.slithir.interpreter.difffuzz.harness import (
    BLOCK,
    SENDERS,
    callable_entries,
    random_abi_value,
    random_calldata,
)
from slither.slithir.interpreter.errors import InterpreterError
from slither.slithir.interpreter.machine import TxResult
from slither.slithir.interpreter.types import type_of

if TYPE_CHECKING:
    from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions


class CompileError(Exception):
    """The program does not compile (a gap of the generator, or of the corpus' settings)."""


@dataclass(frozen=True)
class Violation:
    """A concrete fact the analysis does not cover."""

    function: str
    variable: str
    detail: str

    def __str__(self) -> str:
        return f"{self.function}: {self.variable} {self.detail}"


@dataclass
class OracleReport:
    contract: str
    # Concrete facts checked against the analysis
    checked: int = 0
    # The constructor succeeded (else only its run was checked)
    deployed: bool = False
    violations: list[Violation] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Precision counters, specific to each oracle
    metrics: Counter[str] = field(default_factory=Counter)

    def add(self, violation: Violation) -> None:
        if violation not in self.violations:
            self.violations.append(violation)


class Oracle(Protocol):
    """An interpreter checking an analysis, see `slither.slithir.interpreter.Interpreter`."""

    report: OracleReport

    def deploy(
        self,
        contract: Contract,
        sender: int,
        address: int | None = None,
        args_data: bytes = b"",
        value: int = 0,
    ) -> tuple[TxResult, int]: ...

    def transact(self, sender: int, to: int, data: bytes, value: int = 0) -> TxResult: ...

    def finish(self) -> None:
        """Checks that need the whole run (called once the transactions ran)."""


OracleFactory = Callable[[Contract], Oracle]
# A transaction: sender, calldata and value
Call = tuple[int, bytes, int]


def deploy_args(rng: random.Random, contract: Contract) -> bytes:
    constructor = contract.constructor
    if constructor is None or not constructor.parameters:
        return b""
    types = [type_of(p) for p in constructor.parameters]
    values = [random_abi_value(rng, t, list(SENDERS)) for t in types]
    return encode([abi_type(t) for t in types], values)


def _random_calls(rng: random.Random, contract: Contract, address: int, count: int) -> list[Call]:
    """One call to each entry point, then `count` random ones."""
    entries = callable_entries(contract)
    if not entries:
        return []
    addresses = [*SENDERS, address, 0]
    planned = [*entries, *(rng.choice(entries) for _ in range(count))]
    calls: list[Call] = []
    for name, types, payable in planned:
        data = random_calldata(rng, name, types, addresses)
        calls.append((rng.choice(SENDERS), data, rng.choice([0, 1000]) if payable else 0))
    return calls


def check_contract(
    factory: OracleFactory,
    contract: Contract,
    rng: random.Random,
    transactions: int,
    calls: Iterable[Call] = (),
    deployment: tuple[bytes, int] | None = None,
) -> OracleReport:
    """Deploy `contract` in an oracle (with the constructor arguments and value of
    `deployment`, else random ones), then send it `calls` and random transactions."""
    oracle = factory(contract)
    args, value = deployment or (deploy_args(rng, contract), 0)
    try:
        result, address = oracle.deploy(contract, SENDERS[0], args_data=args, value=value)
    except InterpreterError as error:
        oracle.report.errors.append(f"constructor: {error}")
        return oracle.report
    oracle.report.deployed = result.success
    if not result.success:
        oracle.finish()
        return oracle.report
    for sender, data, value in [*calls, *_random_calls(rng, contract, address, transactions)]:
        try:
            oracle.transact(sender, address, data, value)
        except InterpreterError as error:
            oracle.report.errors.append(f"{data[:4].hex()}: {error}")
    oracle.finish()
    return oracle.report


def check_file(
    factory: OracleFactory,
    path: Path,
    version: str,
    seed: int,
    transactions: int,
    via_ir: bool = False,
) -> list[OracleReport]:
    """Check every deployable contract of a Solidity or Vyper file."""
    from slither.slithir.interpreter.difffuzz.fuzz import compile_file, deployable

    slither = compile_file(path, version, via_ir)
    if isinstance(slither, str):
        raise CompileError(f"{path.name}: {slither}")
    return [
        check_contract(factory, contract, random.Random(f"{seed}:{contract.name}"), transactions)
        for contract in slither.contracts_derived
        if deployable(contract, path)
    ]


def check_source(
    factory: OracleFactory,
    source: str,
    name: str,
    version: str,
    seed: int,
    transactions: int,
    via_ir: bool = False,
) -> list[OracleReport]:
    """Check the contracts of a program given as text (`name` is its file name)."""
    with tempfile.TemporaryDirectory(prefix="slithir-oracle-") as directory:
        path = Path(directory) / name
        path.write_text(source, encoding="utf-8")
        return check_file(factory, path, version, seed, transactions, via_ir)


def deployed_programs(
    factory: OracleFactory,
    version: str,
    options: "GeneratorOptions",
    count: int,
    transactions: int,
) -> Iterator[OracleReport]:
    """The reports of the first `count` generated programs whose contract deploys, from seed 1
    (programs whose constructor reverts are checked too, and also yielded). Raises if fewer
    than `count` deploy among `10 * count` seeds."""
    from slither.slithir.interpreter.difffuzz.fuzz import generated_program

    deployed = 0
    for seed in range(1, 10 * count + 1):
        source = generated_program(seed, version, options)
        reports = check_source(factory, source, f"fuzz_{seed}.sol", version, seed, transactions)
        for report in reports:
            if report.contract == "Fuzz":
                deployed += report.deployed
                yield report
        if deployed >= count:
            return
    raise AssertionError(f"only {deployed} of {10 * count} generated programs deploy")
