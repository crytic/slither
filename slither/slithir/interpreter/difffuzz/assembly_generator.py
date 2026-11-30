"""Inline assembly snippets for generated Solidity programs (solc >= 0.7.0).

The snippets only observe what the interpreter models exactly: words of uint256 and int256
variables (smaller types may hold dirty bits on solc's stack), storage slots and offsets,
memory values through their pointers, transient storage, calldata and return data sizes. They
never observe absolute memory addresses, msize or gas.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from slither.slithir.interpreter.difffuzz.generator import ProgramGenerator, Scope

_BINARY = [
    "add", "sub", "mul", "div", "sdiv", "mod", "smod", "exp", "and", "or", "xor",
    "shl", "shr", "sar", "lt", "gt", "slt", "sgt", "eq", "byte", "signextend",
]  # fmt: skip
_UNARY = ["iszero", "not"]
_TERNARY = ["addmod", "mulmod"]
_LITERALS = ["0", "1", "2", "3", "7", "31", "32", "255", "256", "0xff", "0x8000", "not(0)"]


def _operands(scope: "Scope", extra: list[str]) -> list[str]:
    return [name for name, t in scope.locals if t in ("uint256", "int256")] + extra


def yul_expression(gen: "ProgramGenerator", operands: list[str], depth: int) -> str:
    rng = gen.rng
    if depth <= 0 or rng.random() < 0.3:
        if operands and rng.random() < 0.6:
            return rng.choice(operands)
        return rng.choice(_LITERALS)
    roll = rng.random()
    if roll < 0.15:
        return f"{rng.choice(_UNARY)}({yul_expression(gen, operands, depth - 1)})"
    count = 3 if roll < 0.22 else 2
    name = rng.choice(_TERNARY) if count == 3 else rng.choice(_BINARY)
    args = ", ".join(yul_expression(gen, operands, depth - 1) for _ in range(count))
    return f"{name}({args})"


def _result(gen: "ProgramGenerator") -> tuple[str, list[str]]:
    """A fresh uint256 local that the snippet assigns, and the line that records it."""
    name = gen.fresh("y")
    return name, [f"trace ^= {name};"]


def _arithmetic(gen: "ProgramGenerator", scope: "Scope") -> list[str]:
    name, record = _result(gen)
    operands = _operands(scope, ["t"])
    first = yul_expression(gen, _operands(scope, []), 2)
    return [
        f"uint256 {name};",
        "assembly {",
        f"    let t := {first}",
        f"    {name} := {yul_expression(gen, operands, 3)}",
        "}",
        *record,
    ]


def _storage(gen: "ProgramGenerator", scope: "Scope") -> list[str]:
    name, record = _result(gen)
    variable, _ = gen.rng.choice(gen.state_vars)
    value = yul_expression(gen, _operands(scope, [f"sload({variable}.slot)"]), 2)
    lines = [f"uint256 {name};", "assembly {"]
    if gen.rng.random() < 0.6:
        lines.append(f"    sstore({variable}.slot, {value})")
    lines += [f"    {name} := add(sload({variable}.slot), {variable}.offset)", "}"]
    return [*lines, *record]


def _memory(gen: "ProgramGenerator", scope: "Scope") -> list[str]:
    name, record = _result(gen)
    array = gen.fresh("ma")
    length = gen.rng.randint(1, 3)
    value = yul_expression(gen, _operands(scope, []), 2)
    index = gen.rng.randrange(length)
    lines = [
        f"uint256 {name};",
        f"uint256[] memory {array} = new uint256[]({length});",
        f"{array}[{index}] = trace;",
        "assembly {",
        f"    mstore(add({array}, {32 * (index + 1)}), xor(mload(add({array}, 32)), {value}))",
        f"    {name} := keccak256(add({array}, 32), mul(mload({array}), 32))",
    ]
    if gen.rng.random() < 0.4:
        lines.append(f"    mstore({array}, {gen.rng.randint(0, length)})")
    return [*lines, "}", f"trace += {array}.length;", *record]


def _bytes(gen: "ProgramGenerator", scope: "Scope") -> list[str]:
    name, record = _result(gen)
    data = gen.fresh("mb")
    value = yul_expression(gen, _operands(scope, []), 2)
    return [
        f"uint256 {name};",
        f"bytes memory {data} = abi.encodePacked(trace, uint8({gen.rng.randint(0, 255)}));",
        "assembly {",
        f"    mstore8(add({data}, 32), {value})",
        f"    {name} := mload(add({data}, 32))",
        "}",
        f"bs = {data};",
        *record,
    ]


def _control_flow(gen: "ProgramGenerator", scope: "Scope") -> list[str]:
    name, record = _result(gen)
    rng = gen.rng
    body = yul_expression(gen, _operands(scope, ["i", name]), 2)
    lines = [
        f"uint256 {name};",
        "assembly {",
        f"    for {{ let i := 0 }} lt(i, {rng.randint(0, 5)}) {{ i := add(i, 1) }} {{",
        f"        if eq(i, {rng.randint(0, 3)}) {{ continue }}",
        f"        if gt(i, {rng.randint(1, 4)}) {{ break }}",
        f"        {name} := {body}",
        "    }",
        f"    switch mod({name}, 3)",
        f"    case 0 {{ {name} := add({name}, 1) }}",
        f"    case 1 {{ {name} := f({name}) }}",
        f"    default {{ {name} := not({name}) }}",
        "    function f(v) -> w {",
        "        w := 5",
        "        if gt(v, 100) { leave }",
        f"        w := {yul_expression(gen, ['v', 'w'], 2)}",
        "    }",
        "}",
    ]
    return [*lines, *record]


def _environment(gen: "ProgramGenerator", scope: "Scope") -> list[str]:
    name, record = _result(gen)
    sources = ["calldatasize()", "returndatasize()", "callvalue()", "caller()", "address()"]
    if gen.version >= (0, 8, 24):
        sources.append("tload(7)")
    lines = [f"uint256 {name};", "assembly {"]
    if gen.version >= (0, 8, 24) and gen.rng.random() < 0.5:
        lines.append(f"    tstore(7, {yul_expression(gen, _operands(scope, []), 1)})")
    lines += [f"    {name} := {gen.rng.choice(sources)}", "}"]
    return [*lines, *record]


_SNIPPETS = [_arithmetic, _storage, _memory, _bytes, _control_flow, _environment]


def assembly_statement(gen: "ProgramGenerator", scope: "Scope", depth: int) -> list[str]:
    if gen.version < (0, 7, 0):
        return gen.assignment(scope, depth)
    return gen.rng.choice(_SNIPPETS)(gen, scope)
