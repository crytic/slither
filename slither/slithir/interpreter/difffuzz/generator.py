"""Generate random, compilable Solidity programs that stress SlithIR generation.

Programs are generated type-directed (every expression has a known Solidity type), so nearly all
of them compile.  They mix checked/unchecked arithmetic, conversions, packed storage, mappings,
arrays, structs, storage pointers, modifiers, inheritance, events, custom errors and helper calls
whose side effects record the evaluation order in the `trace` state variable, and operands
that update variables (`++x`, `(x = e)`): solc's two pipelines evaluate operands in different
orders, which SlithIR follows.
"""

import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field

UNSIGNED = [f"uint{bits}" for bits in (8, 16, 32, 64, 128, 256)]
SIGNED = [f"int{bits}" for bits in (8, 16, 32, 64, 128, 256)]
INTS = UNSIGNED + SIGNED
FIXED_BYTES = [f"bytes{size}" for size in (1, 2, 4, 8, 16, 32)]
VALUE_TYPES = INTS + FIXED_BYTES + ["bool", "address"]
MAX_DEPTH = 3


def is_int(t: str) -> bool:
    return t in INTS


def bits(t: str) -> int:
    return int(t.lstrip("uint") or 256)


def signed(t: str) -> bool:
    return t.startswith("int")


def byte_size(t: str) -> int:
    return int(t[5:])


def storage_size(t: str) -> int:
    """Bytes a value of the elementary type t takes in storage"""
    if is_int(t):
        return bits(t) // 8
    if t.startswith("bytes") and t != "bytes":
        return byte_size(t)
    return {"bool": 1, "address": 20}.get(t, 32)


@dataclass(frozen=True)
class GeneratorOptions:
    """Knobs for the generated programs."""

    side_effects_in_short_circuit: bool = True
    # Control flow and aliasing that stress the SSA form: while and do-while loops, locals
    # declared without value in loops, storage pointers assigned on some paths, storage pointer
    # parameters, named returns and early returns
    ssa_stress: bool = False
    # Storage pointers to struct fields and array elements, re-pointed in branches and loops,
    # passed to and returned by internal and library functions and `.push()` references
    # (the storage pointer analysis' soundness oracle)
    storage_pointers: bool = False
    # Conditionals and && / || (with operands that have side effects or revert) also in loop
    # conditions, modifier and base constructor arguments and state variable initializers
    expression_control_flow: bool = True
    # A bank with payouts to msg.sender: external calls preceded by reads and followed by
    # writes of the same balances, with and without checks-effects-interactions, a lock
    # modifier, a per-caller lock and a second call computed from a read after the first
    # (the reentrancy analysis' oracle)
    reentrancy: bool = False
    # Locks in transient storage (solc >= 0.8.24)
    transient_locks: bool = False
    # Inline assembly snippets (solc >= 0.7.0) and transient state variables (solc >= 0.8.28)
    assembly: bool = True


@dataclass
class Slot:
    """An assignable location of a value type: a template filled with an index expression."""

    template: str
    type: str
    index_type: str | None = None


@dataclass
class Scope:
    locals: list[tuple[str, str]] = field(default_factory=list)
    in_unchecked: bool = False
    in_loop: bool = False


def int_range(t: str) -> tuple[int, int]:
    if signed(t):
        return -(1 << (bits(t) - 1)), (1 << (bits(t) - 1)) - 1
    return 0, (1 << bits(t)) - 1


def _is_literal(code: str) -> bool:
    stripped = code.strip("()")
    return stripped.lstrip("-").isdigit() or stripped.startswith("0x")


class ProgramGenerator:
    """Random Solidity programs for one compiler version."""

    def __init__(
        self, seed: int, version: tuple[int, int, int], options: GeneratorOptions | None = None
    ) -> None:
        self.rng = random.Random(seed)
        self.version = version
        self.options = options or GeneratorOptions()
        self.counter = 0
        self.state_vars: list[tuple[str, str]] = []
        self.slots: list[Slot] = []
        self.helpers: list[tuple[str, str, str]] = []
        self.struct_members: list[tuple[str, str]] = []
        self.event_types: list[str] = []
        self.error_types: list[str] = []
        self.allow_calls = True
        # While generating the constructor and the state initializers: they run on fresh zero
        # state, where checks, divisions and decrements would make most programs not deploy
        self.in_constructor = False
        self.dyn_elem = "uint256"

    @property
    def checked(self) -> bool:
        return self.version >= (0, 8, 0)

    def fresh(self, prefix: str) -> str:
        self.counter += 1
        return f"{prefix}{self.counter}"

    def value_type(self) -> str:
        roll = self.rng.random()
        if roll < 0.65:
            return self.rng.choice(INTS)
        if roll < 0.85:
            return self.rng.choice(FIXED_BYTES)
        return self.rng.choice(["bool", "address"])

    # Literals -----------------------------------------------------------------------------

    def int_literal(self, t: str) -> str:
        low, high = int_range(t)
        candidates = [0, 1, 2, 3, 7, 10, 100, 255, high, high - 1, low, low + 1]
        if signed(t):
            candidates += [-1, -2, -7, -100]
        roll = self.rng.random()
        if roll < 0.6:
            value = self.rng.choice(candidates)
        elif roll < 0.85:
            value = self.rng.randint(-50, 300)
        else:
            value = self.rng.randint(low, high)
        value = max(low, min(high, value))
        return f"({value})" if value < 0 else str(value)

    def literal(self, t: str) -> str:
        if is_int(t):
            return self.int_literal(t)
        if t == "bool":
            return self.rng.choice(["true", "false"])
        if t == "address":
            return self.rng.choice(["address(0)", "msg.sender", "address(this)"])
        size = byte_size(t)
        digits = "".join(self.rng.choice("0123456789abcdef00ff") for _ in range(2 * size))
        return f"{t}(0x{digits})"

    # Expressions --------------------------------------------------------------------------

    def leaf(self, t: str, scope: Scope) -> str:
        candidates = [name for name, vt in scope.locals + self.state_vars if vt == t]
        if candidates and self.rng.random() < 0.7:
            return self.rng.choice(candidates)
        return self.literal(t)

    def typed(self, code: str, t: str) -> str:
        """Make sure `code` is not a bare literal (whose type would be a rational constant)."""
        return f"{t}({code})" if _is_literal(code) else code

    def expr(self, t: str, scope: Scope, depth: int) -> str:
        if depth <= 0 or self.rng.random() < 0.2:
            return self.leaf(t, scope)
        if is_int(t):
            return self.int_expr(t, scope, depth)
        if t == "bool":
            return self.bool_expr(scope, depth)
        if t == "address":
            return self.address_expr(scope, depth)
        return self.bytes_expr(t, scope, depth)

    def binary(self, t: str, op: str, scope: Scope, depth: int) -> str:
        left = self.expr(t, scope, depth - 1)
        right = self.expr(t, scope, depth - 1)
        if _is_literal(left) and _is_literal(right):
            left = self.typed(left, t)
        if op in ("/", "%") and _is_literal(right) and right.strip("()") in ("0", "-0"):
            right = "1"
        elif op in ("/", "%") and self.in_constructor:
            right = f"({right} | 1)"
        return f"({left} {op} {right})"

    def shift_amount(self, scope: Scope) -> str:
        unsigned = [name for name, vt in scope.locals + self.state_vars if vt in UNSIGNED]
        if unsigned and self.rng.random() < 0.4:
            return f"({self.rng.choice(unsigned)} % 300)"
        return str(self.rng.choice([0, 1, 3, 7, 8, 15, 31, 64, 200, 255]))

    def int_expr(self, t: str, scope: Scope, depth: int) -> str:
        builders = [
            self.arithmetic,
            self.arithmetic,
            self.arithmetic,
            self.bitwise,
            self.shift,
            self.power,
            self.unary,
            self.int_conversion,
            self.int_conversion,
            self.ternary,
            self.call_expr,
            self.update,
            self.limit,
        ]
        return self.rng.choice(builders)(t, scope, depth)

    def update(self, t: str, scope: Scope, depth: int) -> str:
        """An operand with a side effect that is not a call: `++x`, `x--` or `(x = e)`, whose
        order against the other operands differs between solc's pipelines."""
        counters = re.compile(r"[iw]\d+$")
        targets = [
            name
            for name, vt in scope.locals + self.state_vars
            if vt == t and not counters.match(name)
        ]
        if not targets or not self.allow_calls:
            return self.leaf(t, scope)
        target = self.rng.choice(targets)
        kind = self.rng.choice(["++x", "x++", "--x", "x--", "assign"])
        if kind == "assign":
            return f"({target} = {self.typed(self.expr(t, scope, depth - 1), t)})"
        return f"({kind.replace('x', target)})"

    def arithmetic(self, t: str, scope: Scope, depth: int) -> str:
        if self.in_constructor and self.checked and not scope.in_unchecked:
            # Checked arithmetic on zero state overflows: a state initializer or base
            # constructor argument computes without it
            return self.binary(t, self.rng.choice(["|", "^", "/", "%"]), scope, depth)
        return self.binary(t, self.rng.choice(["+", "-", "*", "/", "%"]), scope, depth)

    def bitwise(self, t: str, scope: Scope, depth: int) -> str:
        return self.binary(t, self.rng.choice(["&", "|", "^"]), scope, depth)

    def shift(self, t: str, scope: Scope, depth: int) -> str:
        base = self.typed(self.expr(t, scope, depth - 1), t)
        operator = self.rng.choice(["<<", ">>"]) if is_int(t) else "<<"
        return f"({base} {operator} {self.shift_amount(scope)})"

    def power(self, t: str, scope: Scope, depth: int) -> str:
        if self.in_constructor and self.checked and not scope.in_unchecked:
            return self.bitwise(t, scope, depth)
        if signed(t) and self.version < (0, 6, 0):
            # solc 0.4 and 0.5 reject a signed base
            return self.bitwise(t, scope, depth)
        base = self.typed(self.expr(t, scope, depth - 1), t)
        return f"({base} ** {self.rng.choice(['0', '1', '2', '3', '7', '8', 'uint8(5)'])})"

    def unary(self, t: str, scope: Scope, depth: int) -> str:
        inner = self.typed(self.expr(t, scope, depth - 1), t)
        return f"(-{inner})" if signed(t) and self.rng.random() < 0.5 else f"(~{inner})"

    def limit(self, t: str, scope: Scope, depth: int) -> str:
        if self.version >= (0, 6, 8):
            return f"type({t}).{self.rng.choice(['max', 'min'])}"
        return self.leaf(t, scope)

    def int_conversion(self, t: str, scope: Scope, depth: int) -> str:
        options = [s for s in INTS if signed(s) == signed(t)]
        options += [s for s in INTS if bits(s) == bits(t) and signed(s) != signed(t)]
        if not signed(t):
            options += [f"bytes{bits(t) // 8}"] if f"bytes{bits(t) // 8}" in FIXED_BYTES else []
        source = self.rng.choice(options)
        inner = self.typed(self.expr(source, scope, depth - 1), source)
        if t == "uint256" and self.rng.random() < 0.15:
            return f"{t}(uint160({self.address_expr(scope, depth - 1)}))"
        if not signed(t) and self.rng.random() < 0.1:
            return f"{t}(uint8(ev))"
        return f"{t}({inner})"

    def ternary(self, t: str, scope: Scope, depth: int) -> str:
        condition = self.bool_expr(scope, depth - 1)
        when_true = self.typed(self.expr(t, scope, depth - 1), t)
        when_false = self.typed(self.expr(t, scope, depth - 1), t)
        return f"({condition} ? {when_true} : {when_false})"

    def controlled(self, t: str, scope: Scope) -> str:
        """A conditional on a condition with && or ||, whose operands may call helpers (side
        effects) or revert: an argument or initializer that branches."""
        when_true = self.typed(self.expr(t, scope, 1), t)
        when_false = self.typed(self.expr(t, scope, 1), t)
        return f"({self.bool_expr(scope, 2)} ? {when_true} : {when_false})"

    def loop_condition(self, bound_check: str, scope: Scope) -> str:
        """`i < n`, or `i < n && c` (the bound first, so that the loop ends)."""
        if self.options.expression_control_flow and self.rng.random() < 0.5:
            return f"{bound_check} && {self.paren(self.bool_expr(scope, 1))}"
        return bound_check

    def call_expr(self, t: str, scope: Scope, depth: int) -> str:
        helpers = [h for h in self.helpers if h[2] == t]
        if not helpers or not self.allow_calls:
            return self.leaf(t, scope)
        name, param, _ = self.rng.choice(helpers)
        return f"{name}({self.expr(param, scope, depth - 1)})"

    def bool_expr(self, scope: Scope, depth: int) -> str:
        if depth <= 0:
            return self.leaf("bool", scope)
        kind = self.rng.choice(["compare", "compare", "not", "and", "or", "call", "leaf"])
        if kind == "call":
            return self.call_expr("bool", scope, depth)
        if kind == "compare":
            t = self.rng.choice(INTS + FIXED_BYTES)
            op = self.rng.choice(["<", ">", "<=", ">=", "==", "!="])
            left = self.expr(t, scope, depth - 1)
            right = self.expr(t, scope, depth - 1)
            if _is_literal(left) and _is_literal(right):
                left = self.typed(left, t)
            return f"({left} {op} {right})"
        if kind == "not":
            return f"(!{self.bool_expr(scope, depth - 1)})"
        if kind in ("and", "or"):
            left = self.bool_expr(scope, depth - 1)
            saved = self.allow_calls
            self.allow_calls = saved and self.options.side_effects_in_short_circuit
            right = self.bool_expr(scope, depth - 1)
            self.allow_calls = saved
            return f"({left} {'&&' if kind == 'and' else '||'} {right})"
        return self.leaf("bool", scope)

    def address_expr(self, scope: Scope, depth: int) -> str:
        roll = self.rng.random()
        if roll < 0.3 and depth > 0:
            inner = self.typed(self.expr("uint256", scope, depth - 1), "uint256")
            return f"address(uint160({inner}))"
        return self.leaf("address", scope)

    def bytes_expr(self, t: str, scope: Scope, depth: int) -> str:
        builders = [
            self.bitwise,
            self.unary_bytes,
            self.shift,
            self.bytes_from_uint,
            self.resize,
            self.bytes_leaf,
        ]
        return self.rng.choice(builders)(t, scope, depth)

    def bytes_leaf(self, t: str, scope: Scope, depth: int) -> str:
        return self.leaf(t, scope)

    def unary_bytes(self, t: str, scope: Scope, depth: int) -> str:
        return f"(~{self.typed(self.expr(t, scope, depth - 1), t)})"

    def bytes_from_uint(self, t: str, scope: Scope, depth: int) -> str:
        source = f"uint{8 * byte_size(t)}"
        return f"{t}({self.typed(self.expr(source, scope, depth - 1), source)})"

    def resize(self, t: str, scope: Scope, depth: int) -> str:
        source = self.rng.choice(FIXED_BYTES)
        inner = self.typed(self.expr(source, scope, depth - 1), source)
        if byte_size(t) == 1 and self.rng.random() < 0.5:
            return f"{inner}[{self.rng.randrange(byte_size(source))}]"
        return f"{t}({inner})"

    # Statements ---------------------------------------------------------------------------

    def slot_target(self, scope: Scope, t: str | None = None) -> tuple[str, str] | None:
        """An assignable value-type location (local, state variable, element or member)."""
        candidates = [(name, vt) for name, vt in scope.locals + self.state_vars]
        for slot in self.slots:
            if self.in_constructor and slot.template.startswith("dyn["):
                # The array is empty in the constructor
                continue
            index = ""
            if slot.index_type is not None:
                index = self.typed(self.expr(slot.index_type, scope, 1), slot.index_type)
            candidates.append((slot.template.format(index=index), slot.type))
        if t is not None:
            candidates = [c for c in candidates if c[1] == t]
        return self.rng.choice(candidates) if candidates else None

    def assignment(self, scope: Scope, depth: int) -> list[str]:
        target = self.slot_target(scope)
        if target is None:
            return []
        name, t = target
        roll = self.rng.random()
        if is_int(t) and roll < 0.25:
            op = self.rng.choice(["+=", "-=", "*=", "/=", "%=", "&=", "|=", "^="])
            return [f"{name} {op} {self.expr(t, scope, depth)};"]
        if is_int(t) and roll < 0.35:
            return [f"{name}{self.rng.choice(['++', '--'])};"]
        if is_int(t) and roll < 0.4:
            return [f"{name} {self.rng.choice(['<<=', '>>='])} {self.shift_amount(scope)};"]
        return [f"{name} = {self.expr(t, scope, depth)};"]

    def declaration(self, scope: Scope, depth: int) -> list[str]:
        if len(scope.locals) >= 7:
            return self.assignment(scope, depth)
        t = self.value_type()
        name = self.fresh("v")
        line = f"{t} {name} = {self.expr(t, scope, depth)};"
        scope.locals.append((name, t))
        return [line]

    def body_size(self, most: int) -> int:
        """Statements in a block: sometimes none, since an empty block adds no CFG node"""
        return 0 if self.rng.random() < 0.15 else self.rng.randint(1, most)

    def nested(
        self, scope: Scope, depth: int, count: int, in_unchecked: bool | None = None
    ) -> list[str]:
        unchecked = scope.in_unchecked if in_unchecked is None else in_unchecked
        inner = Scope(list(scope.locals), unchecked, scope.in_loop)
        lines: list[str] = []
        for _ in range(count):
            lines += self.statement(inner, depth - 1)
        return ["    " + line for line in lines]

    def if_statement(self, scope: Scope, depth: int) -> list[str]:
        lines = [f"if {self.paren(self.bool_expr(scope, 2))} {{"]
        lines += self.nested(scope, depth, self.body_size(3))
        if self.rng.random() < 0.5:
            lines += ["} else {", *self.nested(scope, depth, self.body_size(2))]
        return [*lines, "}"]

    def paren(self, code: str) -> str:
        return code if code.startswith("(") and code.endswith(")") else f"({code})"

    def loop(self, scope: Scope, depth: int) -> list[str]:
        index = self.fresh("i")
        bound = self.rng.randint(0, 4)
        body_scope = Scope([*scope.locals, (index, "uint256")], scope.in_unchecked, True)
        condition = self.loop_condition(f"{index} < {bound}", body_scope)
        lines = [f"for (uint256 {index} = 0; {condition}; {index}++) {{"]
        body = self.nested(body_scope, depth, self.body_size(3))
        if self.rng.random() < 0.3:
            keyword = self.rng.choice(["break", "continue"])
            body.insert(0, f"    if ({index} == {self.rng.randint(0, 3)}) {{ {keyword}; }}")
        return [*lines, *body, "}"]

    def check(self, scope: Scope, depth: int) -> list[str]:
        condition = self.bool_expr(scope, 2)
        roll = self.rng.random()
        if roll < 0.4:
            return [f'require({condition}, "r{self.counter}");']
        if roll < 0.55:
            return [f"require({condition});"]
        if roll < 0.7:
            return [f"assert({condition});"]
        if self.error_types:
            args = ", ".join(self.typed(self.expr(t, scope, 1), t) for t in self.error_types)
            return [f"if (!{self.paren(condition)}) {{ revert Failure({args}); }}"]
        return [f'if (!{self.paren(condition)}) {{ revert("e"); }}']

    def emit(self, scope: Scope, depth: int) -> list[str]:
        args = [self.typed(self.expr(t, scope, 1), t) for t in self.event_types]
        args.append(self.rng.choice(['"x"', "string(bs)", "str"]))
        return [f"emit Note({', '.join(args)});"]

    def swap(self, scope: Scope, depth: int) -> list[str]:
        first = self.slot_target(scope)
        if first is None:
            return []
        second = self.slot_target(scope, first[1])
        if second is None or second[0] == first[0]:
            return self.assignment(scope, depth)
        return [f"({first[0]}, {second[0]}) = ({second[0]}, {first[0]});"]

    def array_ops(self, scope: Scope, depth: int) -> list[str]:
        elem = self.dyn_elem
        roll = self.rng.random()
        if roll < 0.4:
            return [f"dyn.push({self.expr(elem, scope, depth)});"]
        if roll < 0.55:
            if self.version < (0, 5, 0):
                # Arrays have pop from solc 0.5.0: shrink the length instead
                return ["if (dyn.length > 0) { dyn.length--; }"]
            return ["if (dyn.length > 0) { dyn.pop(); }"] if self.in_constructor else ["dyn.pop();"]
        if roll < 0.62:
            return ["delete dyn;"] if self.rng.random() < 0.3 else ["delete fixedArr;"]
        if roll < 0.7:
            # Kind has 3 values: % 4 reverts sometimes, but not in the constructor
            modulus = 3 if self.in_constructor else 4
            value = self.typed(self.expr("uint8", scope, 1), "uint8")
            return [f"ev = Kind(uint8({value}) % {modulus});"]
        if roll < 0.85:
            value = self.typed(self.expr("bytes1", scope, 1), "bytes1")
            return [f"bs.push({value});"]
        return [f'str = "{"z" * self.rng.choice([0, 3, 31, 32, 40])}";']

    def struct_ops(self, scope: Scope, depth: int) -> list[str]:
        key = self.typed(self.expr("uint8", scope, 1), "uint8")
        name, t = self.rng.choice(self.struct_members)
        roll = self.rng.random()
        if roll < 0.35:
            pointer = self.fresh("p")
            return [
                f"Rec storage {pointer} = recs[{key}];",
                f"{pointer}.{name} = {self.expr(t, scope, depth)};",
                f"{pointer}.items.push({self.rng.randint(0, 9)});",
            ]
        if roll < 0.6:
            copy = self.fresh("mem")
            return [
                f"Rec memory {copy} = recs[{key}];",
                f"{copy}.{name} = {self.expr(t, scope, depth)};",
                f"rec = {copy};",
            ]
        if roll < 0.8:
            return [f"delete recs[{key}];"] if self.rng.random() < 0.5 else ["delete rec;"]
        args = ", ".join(self.typed(self.expr(mt, scope, 1), mt) for _, mt in self.struct_members)
        return [f"recs[{key}] = Rec({args}, new uint16[](2));"]

    def unchecked_block(self, scope: Scope, depth: int) -> list[str]:
        if not self.checked or scope.in_unchecked:
            return self.assignment(scope, depth)
        body = self.nested(scope, depth, self.body_size(3), in_unchecked=True)
        return ["unchecked {", *body, "}"]

    def memory_array(self, scope: Scope, depth: int) -> list[str]:
        name = self.fresh("arr")
        length = self.rng.randint(0, 3)
        lines = [f"{self.dyn_elem}[] memory {name} = new {self.dyn_elem}[]({length});"]
        if length:
            index = self.rng.randrange(length)
            lines.append(f"{name}[{index}] = {self.expr(self.dyn_elem, scope, depth)};")
        if self.rng.random() >= 0.6:
            lines.append(f"{name} = dyn;")
            return lines
        if self.version < (0, 7, 3) and storage_size(self.dyn_elem) <= 16:
            # Shrinking an array of packed elements by an assignment leaves parts of the
            # removed slots dirty before solc 0.7.3 (bug DynamicArrayCleanup): empty it first
            lines.append("delete dyn;")
        lines.append(f"dyn = {name};")
        return lines

    def hashing(self, scope: Scope, depth: int) -> list[str]:
        first, second = self.value_type(), self.value_type()
        a = self.typed(self.expr(first, scope, 1), first)
        b = self.typed(self.expr(second, scope, 1), second)
        roll = self.rng.random()
        if roll < 0.4:
            return [f"trace ^= uint256(keccak256(abi.encodePacked({a}, {b})));"]
        if roll < 0.7:
            return [f"bs = abi.encode({a}, {b});"]
        return [f'str = string(abi.encodePacked(str, "{self.rng.choice(["", "y", "yz"])}"));']

    def external_call(self, scope: Scope, depth: int) -> list[str]:
        argument = self.typed(self.expr("uint256", scope, 1), "uint256")
        if self.version < (0, 6, 0) or self.rng.random() < 0.4:
            return [f"trace += this.ext({argument});"]
        return [
            f"try this.ext({argument}) returns (uint256 r) {{",
            "    trace ^= r;",
            "} catch Error(string memory m) {",
            "    str = m;",
            "} catch (bytes memory d) {",
            "    bs = d;",
            "}",
        ]

    def call_statement(self, scope: Scope, depth: int) -> list[str]:
        if not self.helpers:
            return []
        name, param, _ = self.rng.choice(self.helpers)
        return [f"{name}({self.expr(param, scope, depth)});"]

    # SSA stress ---------------------------------------------------------------------------

    def while_loop(self, scope: Scope, depth: int) -> list[str]:
        counter = self.fresh("w")
        bound = self.rng.randint(0, 3)
        inner = Scope([*scope.locals], scope.in_unchecked, True)
        body = self.nested(inner, depth, self.body_size(2))
        if self.rng.random() < 0.5:
            return [
                f"uint256 {counter} = {bound};",
                f"while ({self.loop_condition(f'{counter} > 0', inner)}) {{",
                f"    {counter}--;",
                *body,
                "}",
            ]
        return [
            f"uint256 {counter} = 0;",
            "do {",
            f"    {counter}++;",
            *body,
            f"}} while ({self.loop_condition(f'{counter} < {bound}', inner)});",
        ]

    def fresh_in_loop(self, scope: Scope, depth: int) -> list[str]:
        """Locals declared without value are zero again in each iteration."""
        index = self.fresh("i")
        value = self.fresh("z")
        array = self.fresh("za")
        t = self.rng.choice(UNSIGNED)
        inner = Scope([*scope.locals, (index, "uint256")], scope.in_unchecked, True)
        condition = self.paren(self.bool_expr(inner, 1))
        mixed = f"uint256({value}) % 1000 + {array}[0] + {array}[1] * 2"
        return [
            f"for (uint256 {index} = 0; {index} < {self.rng.randint(1, 3)}; {index}++) {{",
            f"    {t} {value};",
            f"    uint256[3] memory {array};",
            f"    if {condition} {{ {value} = {self.expr(t, inner, 1)}; }}",
            f"    {array}[{index} % 3] = {index} + 1;",
            f"    trace = (trace % 1000) * 7 + {mixed};",
            "}",
        ]

    def pointer_switch(self, scope: Scope, depth: int) -> list[str]:
        """A storage pointer that refers to one of two locations, depending on the path."""
        pointer = self.fresh("q")
        copy = self.fresh("qv")
        name, t = self.rng.choice(self.struct_members)
        key = self.typed(self.expr("uint8", scope, 1), "uint8")
        lines = [
            f"Rec storage {pointer} = recs[{key}];",
            f"if {self.paren(self.bool_expr(scope, 1))} {{ {pointer} = rec; }}",
            f"{pointer}.{name} = {self.expr(t, scope, depth)};",
            f"{t} {copy} = {pointer}.{name};",
        ]
        scope.locals.append((copy, t))
        return lines

    def pointer_call(self, scope: Scope, depth: int) -> list[str]:
        t = self.struct_members[0][1]
        value = self.typed(self.expr(t, scope, depth), t)
        target = "rec" if self.rng.random() < 0.5 else f"recs[{self.rng.randint(0, 3)}]"
        return [f"setRec({target}, {value});"]

    def ssa_statements(self) -> list[tuple[Callable[[Scope, int], list[str]], int]]:
        if not self.options.ssa_stress:
            return []
        return [
            (self.while_loop, 1),
            (self.fresh_in_loop, 1),
            (self.pointer_switch, 1),
            (self.pointer_call, 1),
        ]

    # Storage pointers ---------------------------------------------------------------------

    def rec_value(self, scope: Scope) -> tuple[str, str]:
        name, t = self.rng.choice(self.struct_members)
        return name, self.typed(self.expr(t, scope, 1), t)

    def rec_location(self, scope: Scope) -> str:
        roll = self.rng.random()
        if roll < 0.3:
            return "rec"
        if roll < 0.7:
            return f"recs[{self.typed(self.expr('uint8', scope, 1), 'uint8')}]"
        return "recArr[recArr.length - 1]"

    def field_pointer(self, scope: Scope, depth: int) -> list[str]:
        """A pointer to an array member of a struct element, written through."""
        items = self.fresh("it")
        return [
            f"uint16[] storage {items} = {self.rec_location(scope)}.items;",
            f"{items}.push({self.rng.randint(0, 99)});",
            f"{items}[{items}.length - 1] += 1;",
            f"trace = trace * 5 + {items}.length;",
        ]

    def pointer_chain(self, scope: Scope, depth: int) -> list[str]:
        """An alias of a pointer, re-pointed on one path, written through both."""
        first, second = self.fresh("pa"), self.fresh("pb")
        name, value = self.rec_value(scope)
        other, other_value = self.rec_value(scope)
        condition = self.paren(self.bool_expr(scope, 1))
        return [
            f"Rec storage {first} = {self.rec_location(scope)};",
            f"Rec storage {second} = {first};",
            f"if {condition} {{ {second} = {self.rec_location(scope)}; }}",
            f"{second}.{name} = {value};",
            f"{first}.{other} = {other_value};",
        ]

    def pointer_loop(self, scope: Scope, depth: int) -> list[str]:
        """A pointer re-pointed at every iteration."""
        pointer, index = self.fresh("pl"), self.fresh("j")
        name, value = self.rec_value(scope)
        return [
            f"Rec storage {pointer} = rec;",
            f"for (uint8 {index} = 0; {index} < {self.rng.randint(1, 3)}; {index}++) {{",
            f"    {pointer}.{name} = {value};",
            f"    {pointer} = recs[{index}];",
            "}",
        ]

    def pointer_helpers_call(self, scope: Scope, depth: int) -> list[str]:
        """Storage parameters and returns of internal and internal library functions."""
        name, value = self.rec_value(scope)
        condition = self.paren(self.bool_expr(scope, 1))
        picked = f"pickRec({self.rec_location(scope)}, {self.rec_location(scope)}, {condition})"
        roll = self.rng.random()
        if roll < 0.4:
            return [f"{picked}.{name} = {value};"]
        if roll < 0.7:
            return [f"RecLib.append({self.rec_location(scope)}.items, {self.rng.randint(0, 9)});"]
        target = self.fresh("pr")
        return [f"Rec storage {target} = {picked};", f"{target}.items.push(1);"]

    def pushed_pointer(self, scope: Scope, depth: int) -> list[str]:
        """The reference returned by `.push()` (0.6+)."""
        name, value = self.rec_value(scope)
        pointer = self.fresh("pp")
        return [f"Rec storage {pointer} = recArr.push();", f"{pointer}.{name} = {value};"]

    def pointer_statements(self) -> list[tuple[Callable[[Scope, int], list[str]], int]]:
        if not self.options.storage_pointers or self.version < (0, 6, 0):
            return []
        return [
            (self.field_pointer, 2),
            (self.pointer_chain, 2),
            (self.pointer_loop, 1),
            (self.pointer_helpers_call, 2),
            (self.pushed_pointer, 2),
        ]

    def pointer_declarations(self) -> list[str]:
        if not self.pointer_statements():
            return []
        name = self.struct_members[0][0]
        return [
            "Rec[] recArr;",
            "function pickRec(Rec storage a, Rec storage b, bool c) internal returns (Rec storage) {",
            f"    a.{name} = a.{name};",
            "    if (c) { return a; }",
            "    return b;",
            "}",
        ]

    def pointer_library(self) -> list[str]:
        if not self.pointer_statements():
            return []
        return [
            "library RecLib {",
            "    function append(uint16[] storage a, uint16 v) internal returns (uint16[] storage) {",
            "        a.push(v);",
            "        return a;",
            "    }",
            "}",
        ]

    def statement(self, scope: Scope, depth: int) -> list[str]:
        if depth <= 0:
            return self.assignment(scope, 1)
        kinds = [
            (self.declaration, 4),
            (self.assignment, 6),
            (self.if_statement, 2),
            (self.loop, 1),
            (self.check, 1),
            (self.emit, 1),
            (self.swap, 1),
            (self.array_ops, 2),
            (self.struct_ops, 2),
            (self.unchecked_block, 2),
            (self.call_statement, 1),
            (self.memory_array, 1),
            (self.hashing, 1),
            (self.external_call, 1),
            *self.ssa_statements(),
            *self.pointer_statements(),
            *self.assembly_statements(),
        ]
        if self.in_constructor:
            # Reverting checks and calls through `this` (no code yet) are left to functions
            excluded = {self.check, self.external_call}
            kinds = [(g, w) for g, w in kinds if g not in excluded]
        generators = [g for g, _ in kinds]
        weights = [w for _, w in kinds]
        generator = self.rng.choices(generators, weights)[0]
        return generator(scope, min(depth, MAX_DEPTH))

    def assembly_statements(self) -> list[tuple[Callable[[Scope, int], list[str]], int]]:
        if not self.options.assembly:
            return []
        from slither.slithir.interpreter.difffuzz.assembly_generator import assembly_statement

        return [(lambda scope, depth: assembly_statement(self, scope, depth), 2)]

    # Declarations -------------------------------------------------------------------------

    def declare_storage(self) -> list[str]:
        lines = ["uint256 public trace;"]
        self.state_vars.append(("trace", "uint256"))
        for index in range(self.rng.randint(3, 7)):
            t = self.value_type()
            name = f"s{index}"
            init = f" = {self.literal(t)}" if self.rng.random() < 0.4 else ""
            lines.append(f"{t} public {name}{init};")
            self.state_vars.append((name, t))
        key, value = self.rng.choice(INTS + ["address"]), self.value_type()
        lines.append(f"mapping({key} => {value}) public mp;")
        self.slots.append(Slot("mp[{index}]", value, key))
        self.dyn_elem = self.value_type()
        lines.append(f"{self.dyn_elem}[] public dyn;")
        self.slots.append(Slot("dyn[{index} % (dyn.length + 1)]", self.dyn_elem, "uint256"))
        fixed = self.value_type()
        lines.append(f"{fixed}[3] public fixedArr;")
        self.slots.append(Slot("fixedArr[{index} % 3]", fixed, "uint256"))
        lines += self.declare_struct()
        lines += ["bytes public bs;", "string public str;", "Kind public ev;"]
        if self.options.assembly and self.version >= (0, 8, 28):
            for index in range(self.rng.randint(0, 2)):
                t = self.value_type()
                lines.append(f"{t} transient tr{index};")
                self.state_vars.append((f"tr{index}", t))
        return lines

    def declare_struct(self) -> list[str]:
        self.struct_members = [(f"m{i}", self.value_type()) for i in range(self.rng.randint(1, 4))]
        members = " ".join(f"{t} {name};" for name, t in self.struct_members)
        for name, t in self.struct_members:
            self.slots.append(Slot(f"rec.{name}", t))
            self.slots.append(Slot(f"recs[{{index}}].{name}", t, "uint8"))
        return [
            f"struct Rec {{ {members} uint16[] items; }}",
            "Rec public rec;",
            "mapping(uint8 => Rec) public recs;",
        ]

    def declare_types(self) -> list[str]:
        self.event_types = [self.value_type(), self.value_type()]
        first, second = self.event_types
        lines = ["enum Kind { A, B, C }", f"event Note({first} indexed a, {second} b, string c);"]
        if self.version >= (0, 8, 4):
            self.error_types = [self.value_type(), self.value_type()]
            lines.append(f"error Failure({self.error_types[0]} a, {self.error_types[1]} b);")
        lines.append("modifier tick(uint256 v) { trace = trace * 31 + v; _; trace = trace + 1; }")
        return lines

    def helper(self, index: int) -> list[str]:
        param, result = self.value_type(), self.value_type()
        scope = Scope([("a", param)])
        self.allow_calls = False
        body = [f"trace = trace * 7 + {index + 1};"]
        for _ in range(self.rng.randint(0, 2)):
            body += self.statement(scope, 1)
        body.append(f"return {self.expr(result, scope, 2)};")
        self.allow_calls = True
        self.helpers.append((f"h{index}", param, result))
        header = f"function h{index}({param} a) internal returns ({result}) {{"
        return [header, *["    " + line for line in body], "}"]

    def function(self, index: int) -> list[str]:
        params = [(self.fresh("a"), self.value_type()) for _ in range(self.rng.randint(0, 3))]
        returns = [self.value_type() for _ in range(self.rng.randint(0, 2))]
        named = self.options.ssa_stress and returns and self.rng.random() < 0.5
        outputs = [(self.fresh("r"), t) for t in returns] if named else []
        scope = Scope(list(params) + outputs)
        body: list[str] = []
        statements = self.rng.randint(2, 6)
        early = self.rng.randrange(statements) if self.options.ssa_stress else -1
        for position in range(statements):
            body += self.statement(scope, MAX_DEPTH)
            if position == early:
                body += self.early_return(scope, returns, [name for name, _ in outputs])
        if returns and not named:
            body.append(self.return_statement(scope, returns))
        signature = ", ".join(f"{t} {name}" for name, t in params)
        modifier = ""
        if self.rng.random() < 0.3:
            argument = str(self.rng.randint(1, 9))
            if self.options.expression_control_flow:
                argument = self.controlled("uint256", Scope(list(params)))
            modifier = f" tick({argument})"
        declared = [f"{t} {name}" for name, t in outputs] if named else returns
        result = f" returns ({', '.join(declared)})" if returns else ""
        header = f"function f{index}({signature}) public{modifier}{result} {{"
        return [header, *["    " + line for line in body], "}"]

    def return_statement(self, scope: Scope, returns: list[str]) -> str:
        values = ", ".join(self.expr(t, scope, 2) for t in returns)
        return f"return ({values});" if len(returns) > 1 else f"return {values};"

    def early_return(self, scope: Scope, returns: list[str], outputs: list[str]) -> list[str]:
        if outputs:
            statement = f"return ({', '.join(outputs)});"
        elif returns:
            statement = self.return_statement(scope, returns)
        else:
            statement = "return;"
        return [f"if {self.paren(self.bool_expr(scope, 1))} {{ {statement} }}"]

    # Reentrancy ---------------------------------------------------------------------------

    def bank_members(self) -> list[str]:
        if not self.options.reentrancy or self.version < (0, 6, 2):
            return []
        members = [
            "mapping(address => uint256) public bank;",
            "mapping(address => uint256) public credit;",
            "mapping(address => bool) busy;",
            "uint256 public total;",
            "uint256 locked;",
            "modifier nonReentrant() {",
            "    require(locked == 0);",
            "    locked = 1;",
            "    _;",
            "    locked = 0;",
            "}",
            "function deposit() public payable {",
            "    bank[msg.sender] += msg.value;",
            "    total += msg.value;",
            "}",
            "function addCredit(uint256 x) public {",
            "    credit[msg.sender] += x % 1000;",
            "}",
            "function move(address to, uint256 amt) public {",
            "    require(bank[msg.sender] >= amt);",
            "    bank[msg.sender] -= amt;",
            "    bank[to] += amt;",
            "}",
        ]
        members += self.transient_lock()
        for index in range(self.rng.randint(2, 4)):
            members += self.payout(index)
        return members

    def transient_lock(self) -> list[str]:
        if not self.options.transient_locks or self.version < (0, 8, 24):
            return []
        return [
            "uint256 transient tlocked;",
            "modifier tGuard() {",
            "    require(tlocked == 0);",
            "    tlocked = 1;",
            "    _;",
            "    tlocked = 0;",
            "}",
        ]

    def payout(self, index: int) -> list[str]:
        """A function paying msg.sender out of a balance it read before the call."""
        balance = self.rng.choice(["bank[msg.sender]", "credit[msg.sender]", "total"])
        guard = self.rng.choice(["", "", "modifier", "busy", *(["tGuard"] * self.transient())])
        cei = self.rng.random() < 0.3
        body = [f"uint256 b = {balance};"]
        body += self.rng.choice([["require(b >= amt);"], ["if (b < amt) { return; }"], []])
        effect = self.rng.choice([f"{balance} = b - amt;", f"{balance} -= amt;"])
        if cei:
            body.append(effect)
        body += self.payout_call()
        after = [
            effect,
            "total = total + amt;",
            "credit[msg.sender] = b;",
            "trace = trace * 5 + b;",
        ]
        if not cei:
            body.append(self.rng.choice(after))
        if self.rng.random() < 0.3:
            body += [
                f"uint256 again = {balance};",
                '(bool ok2, ) = msg.sender.call{value: again % (address(this).balance + 1)}("");',
                "trace += ok2 ? 1 : 2;",
            ]
        if guard == "busy":
            body = ["require(!busy[msg.sender]);", "busy[msg.sender] = true;", *body]
            body.append("busy[msg.sender] = false;")
        modifier = {"modifier": " nonReentrant", "tGuard": " tGuard"}.get(guard, "")
        header = f"function pay{index}(uint256 amt) public{modifier} {{"
        return [header, *["    " + line for line in body], "}"]

    def transient(self) -> int:
        return int(self.options.transient_locks and self.version >= (0, 8, 24))

    def payout_call(self) -> list[str]:
        value = "amt % (address(this).balance + 1)"
        return self.rng.choice(
            [
                [f'(bool ok, ) = msg.sender.call{{value: {value}}}("");', "require(ok);"],
                ['(bool ok, ) = msg.sender.call("");', "trace += ok ? 1 : 0;"],
                [f"payable(msg.sender).transfer({value});"],
            ]
        )

    def pointer_helper(self) -> list[str]:
        if not self.options.ssa_stress:
            return []
        name, t = self.struct_members[0]
        return [
            f"function setRec(Rec storage target, {t} value) internal {{",
            f"    target.{name} = value;",
            "    trace = trace * 17 + 1;",
            "}",
        ]

    def base_contract(self) -> list[str]:
        if self.version < (0, 6, 0):
            return []
        self.helpers.append(("step", "uint256", "uint256"))
        constructor = []
        if self.options.expression_control_flow:
            visibility = " public" if self.version < (0, 7, 0) else ""
            constructor = [
                f"    constructor(uint256 seed){visibility} {{ baseCount = uint64(seed % 1000); }}"
            ]
        return [
            "contract FuzzBase {",
            "    uint64 public baseCount;",
            *constructor,
            "    function step(uint256 x) internal virtual returns (uint256) {",
            "        baseCount += 1;",
            "        return x ^ 0x55;",
            "    }",
            "}",
        ]

    def constructor(self, has_base: bool) -> list[str]:
        """The constructor, and the state initializer it runs, which should not revert: then
        the functions of the program can be called. Checked arithmetic runs unchecked."""
        self.in_constructor = True
        constructor_scope = Scope(in_unchecked=self.checked)
        visibility = " public" if self.version < (0, 7, 0) else ""
        base_call = ""
        members = []
        if self.options.expression_control_flow:
            members.append(f"uint256 public seeded = {self.controlled('uint256', Scope())};")
            if has_base:
                base_call = f" FuzzBase({self.controlled('uint256', Scope())})"
        members.append(f"constructor(){visibility}{base_call} {{")
        if self.pointer_statements():
            members.append("    recArr.push();")
        body = []
        for _ in range(self.rng.randint(0, 3)):
            body += self.statement(constructor_scope, 2)
        if self.checked and body:
            body = ["unchecked {", *["    " + line for line in body], "}"]
        members += ["    " + line for line in body]
        members.append("}")
        self.in_constructor = False
        return members

    def program(self) -> str:
        major, minor, patch = self.version
        base = self.base_contract()
        header = "contract Fuzz is FuzzBase {" if base else "contract Fuzz {"
        members = self.declare_types() + self.declare_storage()
        if base:
            members += [
                "function step(uint256 x) internal override returns (uint256) {",
                "    trace = trace * 3 + 2;",
                "    return super.step(x) + 1;",
                "}",
            ]
        for index in range(self.rng.randint(1, 3)):
            members += self.helper(index)
        members += [
            "function hb(uint8 a) internal returns (bool) {",
            "    trace = trace * 11 + a;",
            "    return a % 2 == 0;",
            "}",
            "function ext(uint256 x) external returns (uint256) {",
            '    require(x % 5 != 0, "ext");',
            "    trace = trace * 13 + 1;",
            "    return x * 2;",
            "}",
        ]
        self.helpers.append(("hb", "uint8", "bool"))
        members += self.pointer_helper()
        members += self.pointer_declarations()
        members += self.bank_members()
        members += self.constructor(bool(base))
        for index in range(self.rng.randint(2, 5)):
            members += self.function(index)
        lines = [
            "// SPDX-License-Identifier: UNLICENSED",
            f"pragma solidity {major}.{minor}.{patch};",
            *base,
            *self.pointer_library(),
            header,
            *["    " + line for line in members],
            "}",
        ]
        return "\n".join(lines) + "\n"
