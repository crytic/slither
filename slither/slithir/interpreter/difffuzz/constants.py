"""Differential test of the constant evaluator against solc and revm.

Random literal-only expressions (fractions, signs, `/`, `%`, `**`, shifts, `~`, bitwise
operators, conversions) become `constant` initializers that a function returns. solc compiles
them (the ones it rejects are dropped and counted), revm runs the functions, and each result is
compared with slither.analyses.constant_value.folded_constant: a value must be the returned
one (as uint256 bits), and a call that reverts (a checked overflow) must have no value.

    python -m slither.slithir.interpreter.difffuzz.constants --count 400 --seed 1 [--json]

Needs pyrevm and solc-select.
"""

import argparse
import json
import random
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from crytic_compile import CryticCompile, InvalidCompilation
from Crypto.Hash import keccak

from slither import Slither
from slither.core.variables.state_variable import StateVariable
from slither.slithir.interpreter.difffuzz.evm import EvmBackend
from slither.slithir.interpreter.difffuzz.fuzz import solc_path
from slither.slithir.interpreter.difffuzz.harness import BLOCK, contract_bytecode
from slither.analyses.constant_value import folded_constant

SENDER = 0x1000
TYPES = ("int256", "uint256", "int256", "uint256", "int8", "uint8", "uint128", "bytes4")
_ERROR_LINE = re.compile(r"\.sol:(\d+):\d+:")


@dataclass
class Generator:
    rng: random.Random

    def literal(self) -> str:
        kind = self.rng.randrange(10)
        if kind == 0:
            whole, fraction = self.rng.randrange(20), self.rng.choice(["5", "25", "2", "125"])
            return f"{whole}.{fraction}"
        if kind == 1:
            return f"{self.rng.choice(['1', '2.5', '3'])}e{self.rng.randrange(4)}"
        if kind == 2:
            return hex(self.rng.randrange(1, 1 << self.rng.choice([8, 64, 200])))
        if kind == 3:
            return str(self.rng.randrange(1 << 255))
        return str(self.rng.randrange(1, 100))

    def small(self) -> str:
        """A literal exponent or shift amount"""
        return str(self.rng.choice([0, 1, 2, 3, 7, 8, 63, 64, 200, 255, 256, 300]))

    def expression(self, depth: int) -> str:
        if depth == 0:
            return self.literal()
        kind = self.rng.randrange(12)
        sub = self.expression(depth - 1)
        if kind == 0:
            return f"-({sub})"
        if kind == 1:
            return f"~({sub})"
        if kind == 2:
            exponent = self.rng.choice([self.small(), "-1", "-2", f"({self.small()})"])
            return f"({self.rng.choice(['2', '3', '-2', '10', '0.5', sub])}) ** {exponent}"
        if kind == 3:
            return f"({sub}) {self.rng.choice(['<<', '>>'])} {self.small()}"
        if kind == 4:
            target = self.rng.choice(["int256", "uint256", "int256", "uint256", "uint8"])
            return f"{target}({sub})"
        operator = self.rng.choice(["+", "-", "*", "/", "%", "&", "|", "^", "/", "%", "+", "-"])
        return f"({sub}) {operator} ({self.expression(depth - 1)})"

    def constant(self) -> tuple[str, str]:
        constant_type = self.rng.choice(TYPES)
        expression = self.expression(self.rng.randrange(1, 4))
        if constant_type == "bytes4":
            expression = f"bytes4(uint32({expression}))"
        elif constant_type.startswith("int") or self.rng.random() < 0.4:
            expression = f"{constant_type}({expression})"
        return constant_type, expression


def _program(constants: dict[int, tuple[str, str]], version: str) -> str:
    lines = [f"pragma solidity {version};", "contract C {"]
    for index, (constant_type, expression) in constants.items():
        lines.append(f"    {constant_type} constant C{index} = {expression};")
        lines.append(
            f"    function f{index}() external pure returns ({constant_type}) "
            f"{{ return C{index}; }}"
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def _compile(
    constants: dict[int, tuple[str, str]], version: str, directory: Path
) -> tuple[CryticCompile, dict[int, tuple[str, str]], int]:
    """Compile the constants solc accepts; also return how many it rejects"""
    accepted: dict[int, tuple[str, str]] = dict(constants)
    path = directory / "constants.sol"
    while True:
        path.write_text(_program(accepted, version))
        try:
            return (
                CryticCompile(path.as_posix(), solc=solc_path(version)),
                accepted,
                len(constants) - len(accepted),
            )
        except InvalidCompilation as failure:
            lines = {int(line) for line in _ERROR_LINE.findall(str(failure))}
            # Line 3 + 2 * position declares the position-th constant
            rejected = {
                index for position, index in enumerate(accepted) if 3 + 2 * position in lines
            }
            if not rejected:
                raise
            accepted = {i: c for i, c in accepted.items() if i not in rejected}


def _selector(name: str) -> bytes:
    return keccak.new(digest_bits=256, data=name.encode()).digest()[:4]


def _decode(output: bytes, constant_type: str) -> int:
    """The returned value as uint256 bits; a bytesN as its N bytes, big-endian"""
    if constant_type.startswith("bytes"):
        return int.from_bytes(output[: int(constant_type[5:])], "big")
    return int.from_bytes(output[:32], "big")


@dataclass
class Report:
    generated: int = 0
    rejected_by_solc: int = 0
    agree_value: int = 0
    agree_revert: int = 0
    mismatches: list[dict[str, object]] = field(default_factory=list)


def run(count: int, seed: int, version: str) -> Report:
    generator = Generator(random.Random(seed))
    constants = {index: generator.constant() for index in range(count)}
    report = Report(generated=count)
    with tempfile.TemporaryDirectory() as directory:
        compilation, accepted, report.rejected_by_solc = _compile(
            constants, version, Path(directory)
        )
        contract = Slither(compilation).get_contract_from_name("C")[0]
        code = contract_bytecode(contract)
        assert code is not None
        evm = EvmBackend(BLOCK, trace=False)
        _, address = evm.deploy(SENDER, code)
        assert address is not None
        for index, (constant_type, expression) in accepted.items():
            variable = contract.get_state_variable_from_name(f"C{index}")
            assert variable is not None
            outcome = evm.transact(SENDER, address, _selector(f"f{index}()"))
            actual = (
                _decode(outcome.result.output, constant_type) if outcome.result.success else None
            )
            expected = folded_constant(variable)
            if expected == actual:
                report.agree_value += actual is not None
                report.agree_revert += actual is None
                continue
            report.mismatches.append(
                {
                    "expression": f"{constant_type}({expression})",
                    "evm": repr(actual),
                    "slither": repr(expected),
                }
            )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--count", type=int, default=400)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--version", default="0.8.28")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = run(args.count, args.seed, args.version)
    if args.json:
        print(json.dumps(report.__dict__, indent=2))
    else:
        compared = report.generated - report.rejected_by_solc
        print(
            f"generated {report.generated}, rejected by solc {report.rejected_by_solc}, "
            f"compared {compared}: {report.agree_value} values and {report.agree_revert} "
            f"reverts agree, {len(report.mismatches)} mismatches"
        )
        for mismatch in report.mismatches:
            print(
                f"  {mismatch['expression']}: evm {mismatch['evm']}, slither {mismatch['slither']}"
            )
    return 1 if report.mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
