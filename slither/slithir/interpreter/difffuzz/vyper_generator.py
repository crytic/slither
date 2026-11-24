"""Random Vyper 0.4 programs for the differential fuzzer.

The programs exercise checked arithmetic over signed and unsigned integers, unsafe arithmetic,
conversions that revert, DynArray (append past the bound, pop on empty, out of bounds indexing),
HashMap, structs (copied on assignment), flags, internal calls with default arguments, events,
assertions with and without reason, and the reentrancy lock: a @nonreentrant function calls
another one through raw_call, which fails while the lock is held.
"""

import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field

UNSIGNED = ["uint8", "uint16", "uint64", "uint128", "uint256"]
SIGNED = ["int8", "int128", "int256"]
INTS = UNSIGNED + SIGNED
DECIMAL = "decimal"
DECIMAL_LITERALS = ["0.0", "1.5", "-2.25", "100.0", "0.0000000001", "-7.0", "3.1415926535"]
NUMBER = re.compile(r"\(?-?[0-9.]+\)?")
ARRAY_BOUND = 4
KEYS = 5
INDENT = "    "


def bits(t: str) -> int:
    return int(t.lstrip("uint") or "256")


def is_signed(t: str) -> bool:
    return t.startswith("int")


def int_range(t: str) -> tuple[int, int]:
    if is_signed(t):
        return -(1 << (bits(t) - 1)), (1 << (bits(t) - 1)) - 1
    return 0, (1 << bits(t)) - 1


@dataclass
class Scope:
    """Variables visible in a block: (expression, type)."""

    variables: list[tuple[str, str]] = field(default_factory=list)
    # Inside "for x in self.items" the array must not change (no append, pop or helper call)
    iterating: bool = False
    writes: bool = True


class VyperProgramGenerator:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.counter = 0
        self.helpers: list[tuple[str, list[str], int, str]] = []
        self.calls_allowed = True
        # Depth of the expression being generated (1: a whole right-hand side)
        self.nesting = 0

    def fresh(self, prefix: str) -> str:
        self.counter += 1
        return f"{prefix}{self.counter}"

    def int_type(self) -> str:
        return self.rng.choice(INTS + ["uint256", "uint256", "int256"])

    # Expressions --------------------------------------------------------------------------

    def literal(self, t: str, nonzero: bool = False) -> str:
        if t == DECIMAL:
            value = self.rng.choice(DECIMAL_LITERALS[1:] if nonzero else DECIMAL_LITERALS)
            return f"({value})" if value.startswith("-") else value
        low, high = int_range(t)
        candidates = [0, 1, 2, 3, 7, 10, 100, high, high - 1, low, low + 1]
        if is_signed(t):
            candidates += [-1, -2, -7]
        value = (
            self.rng.choice(candidates) if self.rng.random() < 0.7 else self.rng.randint(low, high)
        )
        value = max(low, min(high, value))
        if nonzero and value == 0:
            value = 1
        return f"({value})" if value < 0 else str(value)

    def variable(self, t: str, scope: Scope) -> str:
        names = [name for name, vt in scope.variables if vt == t]
        if names and self.rng.random() < 0.8:
            return self.rng.choice(names)
        return f"self.s_{t}"

    def leaf(self, t: str, scope: Scope) -> str:
        if t == "bool":
            return self.variable("bool", scope) if self.rng.random() < 0.8 else "True"
        return self.variable(t, scope) if self.rng.random() < 0.7 else self.literal(t)

    def expr(self, t: str, scope: Scope, depth: int) -> str:
        if t == "bool":
            return self.bool_expr(scope, depth)
        if depth <= 0 or self.rng.random() < 0.25:
            return self.leaf(t, scope)
        if t == DECIMAL:
            self.nesting += 1
            try:
                return self.decimal_expr(scope, depth)
            finally:
                self.nesting -= 1
        builders: list[Callable[[str, Scope, int], str]] = [
            self.arithmetic,
            self.arithmetic,
            self.division,
            self.unsafe,
            self.min_max,
            self.conversion,
            self.conversion,
            self.ternary,
            self.call,
            self.power,
            self.collection_read,
        ]
        if t == "uint256":
            builders += [self.bitwise, self.shift, self.length]
        if is_signed(t):
            builders.append(self.negation)
        self.nesting += 1
        try:
            return self.rng.choice(builders)(t, scope, depth)
        finally:
            self.nesting -= 1

    def operand(self, t: str, scope: Scope, depth: int) -> str:
        """An operand that is not a literal: Vyper folds literal operations at compile time."""
        code = self.expr(t, scope, depth - 1)
        return self.variable(t, scope) if NUMBER.fullmatch(code) else code

    def decimal_expr(self, scope: Scope, depth: int) -> str:
        """Decimals: + - * / (truncated toward zero), conversions from and to integers."""
        roll = self.rng.random()
        if roll < 0.5:
            op = self.rng.choice(["+", "-", "*", "/"])
            right = self.expr(DECIMAL, scope, depth - 1)
            if op == "/" and NUMBER.fullmatch(right) and float(right.strip("()")) == 0:
                right = self.literal(DECIMAL, nonzero=True)
            return f"({self.operand(DECIMAL, scope, depth)} {op} {right})"
        if roll < 0.7:
            source = self.rng.choice(["int128", "int8", "uint64"])
            return f"convert({self.operand(source, scope, depth)}, {DECIMAL})"
        if roll < 0.85:
            return self.min_max(DECIMAL, scope, depth)
        return self.ternary(DECIMAL, scope, depth)

    def arithmetic(self, t: str, scope: Scope, depth: int) -> str:
        op = self.rng.choice(["+", "-", "*"])
        return f"({self.operand(t, scope, depth)} {op} {self.expr(t, scope, depth - 1)})"

    def division(self, t: str, scope: Scope, depth: int) -> str:
        op = self.rng.choice(["//", "%"])
        right = (
            self.literal(t, nonzero=True)
            if self.rng.random() < 0.4
            else self.operand(t, scope, depth)
        )
        return f"({self.operand(t, scope, depth)} {op} {right})"

    def unsafe(self, t: str, scope: Scope, depth: int) -> str:
        name = self.rng.choice(["unsafe_add", "unsafe_sub", "unsafe_mul", "unsafe_div"])
        return f"{name}({self.operand(t, scope, depth)}, {self.operand(t, scope, depth)})"

    def min_max(self, t: str, scope: Scope, depth: int) -> str:
        name = self.rng.choice(["min", "max"])
        return f"{name}({self.operand(t, scope, depth)}, {self.expr(t, scope, depth - 1)})"

    def power(self, t: str, scope: Scope, depth: int) -> str:
        return f"({self.operand(t, scope, depth)} ** {self.rng.choice([0, 1, 2, 3])})"

    def negation(self, t: str, scope: Scope, depth: int) -> str:
        return f"(-{self.operand(t, scope, depth)})"

    def bitwise(self, t: str, scope: Scope, depth: int) -> str:
        if self.rng.random() < 0.2:
            return f"(~{self.operand(t, scope, depth)})"
        op = self.rng.choice(["&", "|", "^"])
        return f"({self.operand(t, scope, depth)} {op} {self.expr(t, scope, depth - 1)})"

    def shift(self, t: str, scope: Scope, depth: int) -> str:
        op = self.rng.choice(["<<", ">>"])
        return f"({self.operand(t, scope, depth)} {op} {self.rng.choice([0, 1, 8, 255, 256])})"

    def length(self, t: str, scope: Scope, depth: int) -> str:
        return "len(self.items)"

    def conversion(self, t: str, scope: Scope, depth: int) -> str:
        source = self.rng.choice([s for s in INTS if s != t] + ["bool", DECIMAL])
        return f"convert({self.operand(source, scope, depth)}, {t})"

    def ternary(self, t: str, scope: Scope, depth: int) -> str:
        condition = self.bool_expr(scope, depth - 1)
        return f"({self.expr(t, scope, depth - 1)} if {condition} else {self.expr(t, scope, depth - 1)})"

    def call(self, t: str, scope: Scope, depth: int) -> str:
        helpers = [h for h in self.helpers if h[3] == t]
        # Only whole right-hand sides call: Vyper 0.4.3 evaluates the operands of an operator
        # (self.f() & self.x) in an order of its own, SlithIR from left to right
        if not helpers or not self.calls_allowed or scope.iterating or self.nesting > 1:
            return self.leaf(t, scope)
        name, params, defaults, _ = self.rng.choice(helpers)
        count = self.rng.randint(len(params) - defaults, len(params))
        args = ", ".join(self.expr(p, scope, depth - 1) for p in params[:count])
        return f"self.{name}({args})"

    def collection_read(self, t: str, scope: Scope, depth: int) -> str:
        key = f"({self.operand('uint256', scope, depth)} % {KEYS})"
        if t == "uint256":
            return self.rng.choice(
                [f"self.mp[{key}]", f"self.pairs[{key}].a", f"self.fixed[{key} % 3]"]
            )
        if t == "int128":
            return f"self.pairs[{key}].b"
        return self.leaf(t, scope)

    def bool_expr(self, scope: Scope, depth: int) -> str:
        if depth <= 0:
            return self.leaf("bool", scope)
        kind = self.rng.choice(["compare", "compare", "not", "and", "or", "in", "flag"])
        if kind == "compare":
            t = self.int_type()
            op = self.rng.choice(["<", ">", "<=", ">=", "==", "!="])
            return f"({self.operand(t, scope, depth)} {op} {self.expr(t, scope, depth - 1)})"
        if kind == "not":
            return f"(not {self.bool_expr(scope, depth - 1)})"
        if kind in ("and", "or"):
            return f"({self.bool_expr(scope, depth - 1)} {kind} {self.bool_expr(scope, depth - 1)})"
        if kind == "in":
            value = self.expr("uint256", scope, depth - 1)
            container = self.rng.choice(["self.items", f"[1, 2, {self.literal('uint256')}]"])
            return f"({value} {self.rng.choice(['in', 'not in'])} {container})"
        flag = self.rng.choice(["Role.A", "Role.B", "Role.C", "Role.A | Role.C"])
        return f"({flag} {self.rng.choice(['in', 'not in'])} self.role)"

    # Statements ---------------------------------------------------------------------------

    def block(self, scope: Scope, depth: int, count: int) -> list[str]:
        inner = Scope(list(scope.variables), scope.iterating, scope.writes)
        lines: list[str] = []
        for _ in range(count):
            lines += self.statement(inner, depth - 1)
        return [INDENT + line for line in lines] or [INDENT + "pass"]

    def declaration(self, scope: Scope, depth: int) -> list[str]:
        t = self.rng.choice([*INTS, "bool", DECIMAL])
        name = self.fresh("v")
        line = f"{name}: {t} = {self.expr(t, scope, depth)}"
        scope.variables.append((name, t))
        return [line]

    def assignment(self, scope: Scope, depth: int) -> list[str]:
        t = self.int_type() if self.rng.random() < 0.9 else DECIMAL
        # Parameters and loop variables cannot be assigned
        targets = [name for name, vt in scope.variables if vt == t and name.startswith(("v", "p"))]
        target = self.rng.choice(targets) if targets and self.rng.random() < 0.5 else f"self.s_{t}"
        if self.rng.random() < 0.3:
            return [f"{target} {self.rng.choice(['+=', '-=', '*='])} {self.expr(t, scope, depth)}"]
        return [f"{target} = {self.expr(t, scope, depth)}"]

    def if_statement(self, scope: Scope, depth: int) -> list[str]:
        lines = [
            f"if {self.bool_expr(scope, 2)}:",
            *self.block(scope, depth, self.rng.randint(1, 3)),
        ]
        if self.rng.random() < 0.5:
            lines += ["else:", *self.block(scope, depth, self.rng.randint(1, 2))]
        return lines

    def range_loop(self, scope: Scope, depth: int) -> list[str]:
        index = self.fresh("i")
        inner = Scope([*scope.variables, (index, "uint256")], scope.iterating, scope.writes)
        body = self.block(inner, depth, self.rng.randint(1, 3))
        if self.rng.random() < 0.3:
            body.insert(0, f"{INDENT}if {index} == {self.rng.randint(0, 2)}:")
            body.insert(1, f"{INDENT * 2}{self.rng.choice(['break', 'continue'])}")
        return [f"for {index}: uint256 in range({self.rng.randint(1, 4)}):", *body]

    def array_loop(self, scope: Scope, depth: int) -> list[str]:
        item = self.fresh("x")
        inner = Scope([*scope.variables, (item, "uint256")], True, scope.writes)
        return [
            f"for {item}: uint256 in self.items:",
            *self.block(inner, depth, self.rng.randint(1, 2)),
        ]

    def array_ops(self, scope: Scope, depth: int) -> list[str]:
        if scope.iterating:
            return self.assignment(scope, depth)
        roll = self.rng.random()
        if roll < 0.35:
            return [f"self.items.append({self.expr('uint256', scope, depth)})"]
        if roll < 0.55:
            name = self.fresh("p")
            scope.variables.append((name, "uint256"))
            return [f"{name}: uint256 = self.items.pop()"]
        if roll < 0.75:
            index = f"{self.operand('uint256', scope, depth)} % {ARRAY_BOUND + 1}"
            return [f"self.items[{index}] = {self.expr('uint256', scope, depth)}"]
        name = self.fresh("xs")
        return [
            f"{name}: DynArray[uint256, {ARRAY_BOUND}] = self.items",
            f"{name}.append({self.expr('uint256', scope, depth)})"
            if self.rng.random() < 0.5
            else f"{name}[0] = 9",
            f"self.items = {name}" if self.rng.random() < 0.5 else "pass",
        ]

    def map_ops(self, scope: Scope, depth: int) -> list[str]:
        key = f"{self.operand('uint256', scope, depth)} % {KEYS}"
        roll = self.rng.random()
        if roll < 0.3:
            return [
                f"self.mp[{key}] {self.rng.choice(['=', '+='])} {self.expr('uint256', scope, depth)}"
            ]
        if roll < 0.5:
            return [f"self.pairs[{key}].b = {self.expr('int128', scope, depth)}"]
        if roll < 0.7:
            a, b = self.expr("uint256", scope, depth), self.expr("int128", scope, depth)
            return [f"self.pairs[{key}] = Pair(a={a}, b={b})"]
        copy = self.fresh("pc")
        return [
            f"{copy}: Pair = self.pairs[{key}]",
            f"{copy}.a = {self.expr('uint256', scope, depth)}",
            f"self.pairs[({key} + 1) % {KEYS}] = {copy}",
            f"self.fixed[{self.operand('uint256', scope, depth)} % 4] = {copy}.a",
        ]

    def flag_ops(self, scope: Scope, depth: int) -> list[str]:
        flag = self.rng.choice(["Role.A", "Role.B", "Role.C"])
        op = self.rng.choice(["|", "&", "^"])
        if self.rng.random() < 0.2:
            return ["self.role = ~self.role"]
        return [f"self.role = self.role {op} {flag}"]

    def check(self, scope: Scope, depth: int) -> list[str]:
        # A comparison of a variable: Vyper rejects assertions that fail at compile time
        t = self.int_type()
        op = self.rng.choice(["<", ">", "<=", ">=", "!="])
        condition = f"{self.variable(t, scope)} {op} {self.expr(t, scope, 1)}"
        if self.rng.random() < 0.5:
            return [f'assert {condition}, "c{self.counter}"']
        return [f"assert {condition}"]

    def emit(self, scope: Scope, depth: int) -> list[str]:
        return [f"log Note(a={self.expr('uint256', scope, 1)}, b={self.expr('int128', scope, 1)})"]

    def reentrant_call(self, scope: Scope, depth: int) -> list[str]:
        name = self.fresh("ok")
        scope.variables.append((name, "bool"))
        return [f'{name}: bool = raw_call(self, method_id("locked()"), revert_on_failure=False)']

    def statement(self, scope: Scope, depth: int) -> list[str]:
        if depth <= 0:
            return self.assignment(scope, 1)
        kinds: list[tuple[Callable[[Scope, int], list[str]], int]] = [
            (self.declaration, 4),
            (self.assignment, 5),
            (self.if_statement, 2),
            (self.range_loop, 1),
            (self.array_loop, 1),
            (self.array_ops, 3),
            (self.map_ops, 2),
            (self.flag_ops, 1),
            (self.check, 1),
            (self.emit, 1),
        ]
        if self.calls_allowed:
            kinds.append((self.reentrant_call, 1))
        generators = [g for g, _ in kinds]
        return self.rng.choices(generators, [w for _, w in kinds])[0](scope, min(depth, 3))

    # Declarations -------------------------------------------------------------------------

    def declarations(self) -> list[str]:
        lines = [
            "# pragma version ^0.4.0",
            "",
            "flag Role:",
            f"{INDENT}A",
            f"{INDENT}B",
            f"{INDENT}C",
            "",
            "struct Pair:",
            f"{INDENT}a: uint256",
            f"{INDENT}b: int128",
            "",
            "event Note:",
            f"{INDENT}a: indexed(uint256)",
            f"{INDENT}b: int128",
            "",
        ]
        lines += [f"s_{t}: public({t})" for t in [*INTS, DECIMAL]]
        lines += [
            "s_bool: public(bool)",
            f"items: public(DynArray[uint256, {ARRAY_BOUND}])",
            "fixed: public(uint256[4])",
            "mp: public(HashMap[uint256, uint256])",
            "pairs: public(HashMap[uint256, Pair])",
            "role: public(Role)",
            "entered: public(uint256)",
            "",
        ]
        return lines

    def parameters(self, count: int, defaults: int) -> tuple[list[tuple[str, str]], str]:
        params = [
            (self.fresh("a_"), self.int_type() if self.rng.random() < 0.85 else "bool")
            for _ in range(count)
        ]
        rendered = []
        for index, (name, t) in enumerate(params):
            default = (
                f" = {self.literal(t) if t != 'bool' else 'True'}"
                if index >= count - defaults
                else ""
            )
            rendered.append(f"{name}: {t}{default}")
        return params, ", ".join(rendered)

    def helper(self, index: int) -> list[str]:
        count = self.rng.randint(1, 2)
        defaults = self.rng.randint(0, count)
        params, signature = self.parameters(count, defaults)
        result = self.int_type()
        scope = Scope(list(params))
        self.calls_allowed = False
        body = [f"self.entered += {index + 1}"]
        for _ in range(self.rng.randint(0, 2)):
            body += self.statement(scope, 2)
        body.append(f"return {self.expr(result, scope, 2)}")
        self.calls_allowed = True
        self.helpers.append((f"h{index}", [t for _, t in params], defaults, result))
        header = ["@internal", f"def h{index}({signature}) -> {result}:"]
        return [*header, *[INDENT + line for line in body], ""]

    def function(self, index: int) -> list[str]:
        count = self.rng.randint(0, 3)
        params, signature = self.parameters(count, self.rng.randint(0, min(count, 1)))
        result = self.int_type() if self.rng.random() < 0.7 else None
        scope = Scope(list(params))
        body: list[str] = []
        for _ in range(self.rng.randint(2, 6)):
            body += self.statement(scope, 3)
        if result is not None:
            body.append(f"return {self.expr(result, scope, 2)}")
        decorators = ["@external"] + (["@nonreentrant"] if self.rng.random() < 0.3 else [])
        returns = f" -> {result}" if result is not None else ""
        return [
            *decorators,
            f"def f{index}({signature}){returns}:",
            *[INDENT + line for line in body],
            "",
        ]

    def fixed_functions(self) -> list[str]:
        return [
            "@external",
            "@nonreentrant",
            "def locked() -> uint256:",
            f"{INDENT}self.entered += 1000",
            f"{INDENT}return self.entered",
            "",
            "@deploy",
            "def __init__():",
            f"{INDENT}self.s_uint256 = 5",
            f"{INDENT}self.items.append(3)",
            f"{INDENT}self.role = Role.B",
            "",
        ]

    def program(self) -> str:
        lines = self.declarations() + self.fixed_functions()
        for index in range(self.rng.randint(1, 3)):
            lines += self.helper(index)
        for index in range(self.rng.randint(2, 5)):
            lines += self.function(index)
        return "\n".join(lines) + "\n"
