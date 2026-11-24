"""
Differential test of the Vyper frontend: the bytecode compiled by Vyper (run by titanoboa) and
Slither's IR of the same program (run by the evaluator of slithir_evaluator.py) must agree
on the value returned or on reverting, and on the public state, for fuzzed inputs.

Requires titanoboa, which is not a dependency of Slither:
    pip install titanoboa
"""

from __future__ import annotations

import copy
import random
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from slither import Slither
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.elementary_type import ElementaryType, MaxValues, MinValues
from slither.core.solidity_types.type import Type
from slither.core.variables.variable import Variable
from tests.e2e.vyper_parsing.differential.slithir_evaluator import (
    Environment,
    Evaluator,
    Revert,
    Unsupported,
)

boa = pytest.importorskip("boa")

CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
# `*_module.vy` files are imported by other programs of the corpus
CORPUS = sorted(p for p in CORPUS_DIR.glob("*.vy") if not p.stem.endswith("_module"))
RUNS_PER_FUNCTION = 40
REVERT = "revert"


def _integer_values(name: str, rng: random.Random) -> int:
    low, high = MinValues[name], MaxValues[name]
    assert low is not None and high is not None, name
    boundaries = [low, low + 1, high, high - 1, 0, 1, 2, 3, 7, 9, 10, 100, 1000]
    boundaries = [b for b in boundaries if low <= b <= high]
    if rng.random() < 0.5:
        return rng.choice(boundaries)
    small = rng.random() < 0.5
    return rng.randint(max(low, -300), min(high, 300)) if small else rng.randint(low, high)


def random_value(t: Type, rng: random.Random) -> Any:
    if isinstance(t, ElementaryType):
        if t.name == "bool":
            return rng.random() < 0.5
        if t.name == "address":
            return rng.choice([0, 1, 2**160 - 1])
        return _integer_values(t.name, rng)
    if isinstance(t, BoundedArrayType):
        return [random_value(t.type, rng) for _ in range(rng.randint(0, t.max_length))]
    if isinstance(t, ArrayType) and t.length_value is not None:
        return [random_value(t.type, rng) for _ in range(int(str(t.length_value)))]
    raise Unsupported(f"No generator for {t}")


def normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple(normalize(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return tuple(normalize(v) for v in value)
    if isinstance(value, str) and value.startswith("0x"):
        return int(value, 16)
    if isinstance(value, bool):
        return value
    return value


def _type(variable: Variable) -> Type:
    found = variable.type
    if not isinstance(found, Type):
        raise Unsupported(f"Untyped parameter {variable.name}")
    return found


def _boa_argument(value: Any, t: Type) -> Any:
    if isinstance(t, ElementaryType) and t.name == "address":
        return f"0x{value:040x}"
    return value


def _entry_points(contract: Contract) -> Iterator[Function]:
    for function in contract.functions:
        if function.visibility == "external" and not function.is_constructor:
            yield function


def _public_getters(contract: Contract) -> list[str]:
    return [
        v.name
        for v in contract.state_variables
        if v.visibility == "public" and isinstance(v.type, ElementaryType) and v.name is not None
    ]


class DifferentialRun:
    def __init__(self, path: Path) -> None:
        self.deployed = boa.load(str(path))
        slither = Slither(str(path))
        self.contract = next(c for c in slither.contracts if c.name == path.stem)
        environment = Environment(
            sender=int(str(boa.env.eoa), 16), self_address=int(str(self.deployed.address), 16)
        )
        self.evaluator = Evaluator(self.contract, environment)
        constructor = self.contract.constructor
        if constructor is not None and constructor.is_implemented:
            self.evaluator.call(constructor, [])
        self.mismatches: list[str] = []
        self.outcomes: list[Any] = []

    def _expected(self, function: Function, arguments: list[Any]) -> Any:
        boa_arguments = [
            _boa_argument(a, _type(p)) for a, p in zip(arguments, function.parameters, strict=True)
        ]
        try:
            return normalize(getattr(self.deployed, function.name)(*boa_arguments))
        except boa.BoaError:
            return REVERT

    def _actual(self, function: Function, arguments: list[Any]) -> Any:
        storage = {k: copy.deepcopy(v) for k, v in self.evaluator.storage.items()}
        try:
            returned = self.evaluator.call(function, arguments)
        except Revert:
            self.evaluator.storage = storage
            return REVERT
        if not returned:
            return None
        return normalize(returned[0] if len(returned) == 1 else returned)

    def check_call(self, function: Function, arguments: list[Any]) -> None:
        expected = self._expected(function, arguments)
        actual = self._actual(function, arguments)
        self.outcomes.append(expected)
        if expected != actual:
            self.mismatches.append(
                f"{function.name}{tuple(arguments)}: vyper {expected!r}, slithir {actual!r}"
            )
        for name in _public_getters(self.contract):
            variable = self.contract.get_state_variable_from_name(name)
            assert variable is not None
            expected_state = normalize(getattr(self.deployed, name)())
            actual_state = normalize(self.evaluator.storage[variable])
            if expected_state != actual_state:
                self.mismatches.append(
                    f"state {name} after {function.name}{tuple(arguments)}: "
                    f"vyper {expected_state!r}, slithir {actual_state!r}"
                )


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.stem)
def test_vyper_differential(path: Path) -> None:
    run = DifferentialRun(path)
    rng = random.Random(f"slither-{path.stem}")
    for function in _entry_points(run.contract):
        for _ in range(RUNS_PER_FUNCTION):
            arguments = [random_value(_type(p), rng) for p in function.parameters]
            run.check_call(function, arguments)
    assert not run.mismatches, "\n".join(run.mismatches[:30])
    # The inputs must not only exercise reverting paths
    reverts = sum(1 for outcome in run.outcomes if outcome == REVERT)
    assert reverts < len(run.outcomes)
