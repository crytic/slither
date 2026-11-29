"""Parse solc semantic tests (isoltest files: test/libsolidity/semanticTests in ethereum/solidity).

A test is Solidity source, optional settings after `// ====` and, after `// ----`, the calls to
make with the expected outcome of each:

    // f(uint256,bytes32): 1, left(0x42) -> 2, "abc"
    // g(), 1 ether -> FAILURE, hex"4e487b71", 0x11
    // ~ emit E(uint256): #1, 2

Arguments and results are ABI words written as literals; the expected output is the concatenation
of the words. This follows test/libsolidity/util/TestFileParser.cpp of solc 0.8.39.
"""

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

WORD = 32
UINT256 = 1 << 256

# Calls that isoltest answers itself instead of calling the contract
BUILTINS = frozenset(
    {"isoltest_builtin_test", "isoltest_side_effects_test", "balance", "storageEmpty", "account"}
)
_KEYWORDS = frozenset({"true", "false", "ether", "wei", "left", "right", "library", "hex", "gas"})
_KEYWORDS |= {"FAILURE"}
_GAS_RUNS = frozenset(
    {"ir", "irOptimized", "legacy", "legacyOptimized", "ssaCFG", "ssaCFGOptimized"}
)
_STRING_ESCAPES = {"\\": "\\", "n": "\n", "r": "\r", "t": "\t", "0": "\0"}


class FormatError(Exception):
    """The test file does not follow the isoltest format (as this parser understands it)."""


class CallKind(Enum):
    CALL = "call"
    CONSTRUCTOR = "constructor"
    LOW_LEVEL = "low-level"
    LIBRARY = "library"
    BUILTIN = "builtin"


@dataclass(frozen=True)
class ExpectedEvent:
    """`~ emit Sig(types) [from 0xaddress]: #topic, word, ...` (Sig is `<anonymous>` for none)."""

    signature: str | None
    emitter: int | None
    topics: tuple[bytes, ...]
    data: bytes


@dataclass
class ExpectedCall:
    kind: CallKind
    signature: str
    line: int
    value: int = 0
    arguments: bytes = b""
    # Literal text of each argument, which the builtins read
    argument_texts: list[str] = field(default_factory=list)
    failure: bool = False
    output: bytes = b""
    events: list[ExpectedEvent] = field(default_factory=list)
    # A side effect that is not an event (only produced by isoltest's own builtins)
    other_effects: list[str] = field(default_factory=list)
    library_file: str = ""


@dataclass
class SemanticTest:
    path: Path
    # Source unit name to content; the main source is the last one
    sources: dict[str, str]
    main: str
    external_sources: list[str]
    settings: dict[str, str]
    calls: list[ExpectedCall]


# Sources and settings ------------------------------------------------------------------------

_SOURCE = re.compile(r"^==== Source:(.*)====\s*$")
_EXTERNAL = re.compile(r"^==== ExternalSource:(.*)====\s*$")


@dataclass
class _Header:
    sources: dict[str, str] = field(default_factory=dict)
    external: list[str] = field(default_factory=list)
    settings: dict[str, str] = field(default_factory=dict)
    name: str = ""
    lines: list[str] = field(default_factory=list)

    def flush(self) -> None:
        if self.name or self.lines:
            self.sources[self.name] = "".join(self.lines)
        self.lines = []


def _read_header(lines: list[str]) -> tuple[_Header, int]:
    """Sources and settings, and the index of the line after `// ----`."""
    header = _Header()
    in_source = True
    for index, line in enumerate(lines):
        if line.startswith("// ----"):
            header.flush()
            return header, index + 1
        if line.startswith("// ===="):
            in_source = False
        elif in_source:
            _source_line(header, line)
        elif line.startswith("// ") and ":" in line:
            key, value = line[3:].split(":", 1)
            header.settings[key.strip()] = value.strip()
        else:
            raise FormatError(f"line {index + 1}: expected a setting, got {line!r}")
    raise FormatError("no `// ----` line: the file has no expectations")


def _source_line(header: _Header, line: str) -> None:
    source = _SOURCE.match(line)
    external = _EXTERNAL.match(line)
    if source:
        header.flush()
        header.name = source.group(1).strip()
        if header.name in header.sources:
            raise FormatError(f"source {header.name!r} defined twice")
    elif external:
        header.flush()
        header.external.append(external.group(1).strip())
    else:
        header.lines.append(line + "\n")


def parse_file(path: Path) -> SemanticTest:
    lines = path.read_text(encoding="utf-8").split("\n")
    header, start = _read_header(lines)
    expectations = [(start + offset + 1, line) for offset, line in enumerate(lines[start:])]
    calls = ExpectationParser(expectations).calls()
    if not calls:
        raise FormatError("no calls after `// ----`")
    return SemanticTest(path, header.sources, header.name, header.external, header.settings, calls)


# Tokens --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str
    text: str
    line: int


_PUNCTUATION = {"(": "(", ")": ")", "[": "[", "]": "]", ":": ":", ",": ","}


class Scanner:
    """isoltest's scanner: the expectation lines are joined, `//` starts a (logical) line."""

    def __init__(self, lines: list[tuple[int, str]], effect: bool = False) -> None:
        # In the values of a side effect, `#` marks an indexed value instead of a comment
        self.effect = effect
        self.text = ""
        self.lines: list[tuple[int, int]] = []
        for number, line in lines:
            self.lines.append((len(self.text), number))
            self.text += line
        self.pos = 0

    def line_at(self, pos: int) -> int:
        number = self.lines[0][1] if self.lines else 0
        for start, line in self.lines:
            if start > pos:
                break
            number = line
        return number

    def tokens(self) -> list[Token]:
        tokens: list[Token] = []
        while True:
            token = self._next()
            if token.kind == "eos":
                tokens.append(token)
                return tokens
            tokens.append(token)

    def _next(self) -> Token:
        text = self.text
        while self.pos < len(text) and text[self.pos].isspace():
            self.pos += 1
        line = self.line_at(self.pos)
        if self.pos >= len(text):
            return Token("eos", "", line)
        start = self.pos
        char = text[start]
        if char in _PUNCTUATION:
            self.pos += 1
            return Token(char, char, line)
        return self._compound(char, line)

    def _compound(self, char: str, line: int) -> Token:
        text = self.text
        two = text[self.pos : self.pos + 2]
        if two in ("//", "->"):
            self.pos += 2
            return Token("newline" if two == "//" else "->", two, line)
        if char == "-":
            self.pos += 1
            return Token("-", "-", line)
        if char == "~":
            end = text.find("/", self.pos)
            end = len(text) if end < 0 else end
            effect = text[self.pos + 1 : end]
            self.pos = end
            return Token("effect", effect.strip(), line)
        if char == "#" and self.effect:
            self.pos += 1
            return Token("indexed", "#", line)
        if char == "#":
            end = text.find("#", self.pos + 1)
            if end < 0:
                raise FormatError(f"line {line}: unterminated comment")
            comment = text[self.pos + 1 : end]
            self.pos = end + 1
            return Token("comment", comment, line)
        return self._literal(char, line)

    def _literal(self, char: str, line: int) -> Token:
        if char == '"':
            return Token("string", self._string(line), line)
        match = re.compile(r"0x[0-9a-fA-F]*|[0-9][0-9.]*|[A-Za-z_$][A-Za-z0-9_$]*").match(
            self.text, self.pos
        )
        if match is None:
            raise FormatError(f"line {line}: unexpected character {char!r}")
        self.pos = match.end()
        word = match.group(0)
        if word.startswith("0x"):
            return Token("hex-number", word, line)
        if word[0].isdigit():
            return Token("number", word, line)
        return Token(word if word in _KEYWORDS else "identifier", word, line)

    def _string(self, line: int) -> str:
        """A double-quoted literal with isoltest's escapes; returned as latin-1 text of bytes."""
        text = self.text
        self.pos += 1
        out: list[str] = []
        while self.pos < len(text) and text[self.pos] != '"':
            if text[self.pos] != "\\":
                out.append(text[self.pos])
                self.pos += 1
                continue
            out.append(self._escape(line))
        if self.pos >= len(text):
            raise FormatError(f"line {line}: unterminated string")
        self.pos += 1
        return "".join(out)

    def _escape(self, line: int) -> str:
        text = self.text
        escape = text[self.pos + 1 : self.pos + 2]
        if escape in _STRING_ESCAPES:
            self.pos += 2
            return _STRING_ESCAPES[escape]
        if escape != "x":
            raise FormatError(f"line {line}: invalid escape \\{escape}")
        digits = re.compile(r"[0-9a-fA-F]{1,2}").match(text, self.pos + 2)
        if digits is None:
            raise FormatError(f"line {line}: \\x without hex digits")
        self.pos = digits.end()
        return chr(int(digits.group(0), 16))


# Literal values ------------------------------------------------------------------------------


def _align(data: bytes, alignment: str, line: int) -> bytes:
    if len(data) > WORD:
        raise FormatError(f"line {line}: literal of {len(data)} bytes cannot be padded")
    padding = bytes(WORD - len(data))
    return data + padding if alignment == "left" else padding + data


def _hex_bytes(digits: str, line: int) -> bytes:
    digits = digits.replace(" ", "")
    if len(digits) % 2:
        digits = "0" + digits
    try:
        return bytes.fromhex(digits)
    except ValueError as error:
        raise FormatError(f"line {line}: invalid hex {digits!r}") from error


def _number_bytes(text: str, negative: bool, line: int) -> bytes:
    if "." in text:
        raise FormatError(f"line {line}: fixed point literal {text} is not supported")
    value = -int(text) if negative else int(text)
    if not -(UINT256 >> 1) <= value < UINT256:
        raise FormatError(f"line {line}: {value} does not fit a word")
    return (value % UINT256).to_bytes(WORD, "big")


@dataclass(frozen=True)
class Parameter:
    """One literal: its ABI bytes (a FAILURE marker has none)."""

    data: bytes
    text: str
    failure: bool = False


# Expectations --------------------------------------------------------------------------------


class ExpectationParser:
    """The call lines after `// ----`."""

    def __init__(self, lines: list[tuple[int, str]], effect: bool = False) -> None:
        self.tokens = Scanner(lines, effect).tokens()
        self.index = 0

    @property
    def current(self) -> Token:
        return self.tokens[self.index]

    def accept(self, kind: str) -> Token | None:
        token = self.current
        if token.kind != kind:
            return None
        self.index += 1
        return token

    def expect(self, kind: str) -> Token:
        token = self.accept(kind)
        if token is None:
            current = self.current
            raise FormatError(f"line {current.line}: expected {kind}, got {current.text!r}")
        return token

    def calls(self) -> list[ExpectedCall]:
        calls: list[ExpectedCall] = []
        while self.current.kind != "eos":
            self.accept("newline")
            if self.current.kind == "eos":
                break
            if self.accept("gas"):
                self._skip_gas(calls)
                continue
            call = self._library() if self.accept("library") else self._call()
            self.accept("newline")
            self._side_effects(call)
            calls.append(call)
        return calls

    def _skip_gas(self, calls: list[ExpectedCall]) -> None:
        if not calls:
            raise FormatError(f"line {self.current.line}: gas expectation before any call")
        run = self.expect("identifier")
        if run.text not in _GAS_RUNS:
            raise FormatError(f"line {run.line}: unknown gas run {run.text!r}")
        if self.current.kind == "identifier" and self.current.text == "code":
            self.index += 1
        self.expect(":")
        self.expect("number")

    def _library(self) -> ExpectedCall:
        line = self.expect(":").line
        library_file = ""
        if self.current.kind == "string":
            library_file = self.expect("string").text
            self.expect(":")
        else:
            self.accept(":")
        name = self.expect("identifier").text
        return ExpectedCall(CallKind.LIBRARY, name, line, library_file=library_file)

    def _call(self) -> ExpectedCall:
        line = self.current.line
        signature, low_level = self._signature()
        kind = CallKind.LOW_LEVEL if low_level else CallKind.CALL
        if signature in BUILTINS:
            kind = CallKind.BUILTIN
        elif signature == "constructor()":
            kind = CallKind.CONSTRUCTOR
        call = ExpectedCall(kind, signature, line)
        if self.accept(","):
            call.value = self._value()
        if self.accept(":"):
            arguments = self._parameters(required=True)
            call.arguments = b"".join(p.data for p in arguments)
            call.argument_texts = [p.text for p in arguments]
        self._skip_layout()
        if self.accept("->"):
            results = self._parameters(required=False)
            call.failure = bool(results) and results[0].failure
            call.output = b"".join(p.data for p in results)
            self.accept("newline")
        self.accept("comment")
        return call

    def _skip_layout(self) -> None:
        self.accept("newline")
        self.accept("comment")
        self.accept("newline")

    def _signature(self) -> tuple[str, bool]:
        name = self.accept("identifier")
        if name is not None and name.text in BUILTINS and self.current.kind != "(":
            return name.text, False
        self.expect("(")
        parameters: list[str] = []
        if self.current.kind != ")":
            parameters.append(self._type())
            while self.accept(","):
                parameters.append(self._type())
        self.expect(")")
        if name is None and parameters:
            raise FormatError(f"line {self.current.line}: parameters without a function name")
        return f"{name.text if name else ''}({','.join(parameters)})", name is None

    def _type(self) -> str:
        if self.accept("("):
            members = [self._type()]
            while self.accept(","):
                members.append(self._type())
            self.expect(")")
            text = f"({','.join(members)})"
        else:
            text = self.expect("identifier").text
        while self.accept("["):
            size = self.accept("number")
            self.expect("]")
            text += f"[{size.text if size else ''}]"
        return text

    def _value(self) -> int:
        amount = self.expect("number")
        if "." in amount.text:
            raise FormatError(f"line {amount.line}: fractional call value")
        if self.accept("ether"):
            return int(amount.text) * 10**18
        self.expect("wei")
        return int(amount.text)

    def _parameters(self, required: bool) -> list[Parameter]:
        first = self._parameter()
        if first is None:
            if required:
                raise FormatError(f"line {self.current.line}: no argument provided")
            return []
        parameters = [first]
        while self.accept(","):
            parameter = self._parameter()
            if parameter is None:
                raise FormatError(f"line {self.current.line}: missing value after ','")
            parameters.append(parameter)
        return parameters

    def _parameter(self) -> Parameter | None:
        self.accept("newline")
        alignment = ""
        for side in ("left", "right"):
            if self.accept(side):
                self.expect("(")
                alignment = side
        parameter = self._literal(alignment)
        if alignment and parameter is not None:
            self.expect(")")
        return parameter

    def _literal(self, alignment: str) -> Parameter | None:
        negative = self.accept("-") is not None
        token = self.current
        line = token.line
        if negative and token.kind != "number":
            raise FormatError(f"line {line}: '-' before {token.text!r}")
        if token.kind == "number":
            self.index += 1
            data = _number_bytes(token.text, negative, line)
            if alignment == "left":
                data = _align(data.lstrip(b"\0"), "left", line)
            return Parameter(data, ("-" if negative else "") + token.text)
        return self._other_literal(token, alignment)

    def _other_literal(self, token: Token, alignment: str) -> Parameter | None:
        line = token.line
        if token.kind in ("true", "false"):
            self.index += 1
            return Parameter(_align(bytes([token.kind == "true"]), alignment, line), token.text)
        if token.kind == "hex-number":
            self.index += 1
            return Parameter(_align(_hex_bytes(token.text[2:], line), alignment, line), token.text)
        if token.kind == "string":
            self.index += 1
            if alignment:
                raise FormatError(f"line {line}: string literals cannot be aligned")
            return Parameter(_align(token.text.encode("latin-1"), "left", line), token.text)
        if token.kind == "hex":
            self.index += 1
            if alignment:
                raise FormatError(f"line {line}: hex strings cannot be aligned")
            digits = self.expect("string").text
            return Parameter(_hex_bytes(digits, line), f'hex"{digits}"')
        if token.kind == "FAILURE":
            self.index += 1
            return Parameter(b"", "FAILURE", failure=True)
        return None

    def _side_effects(self, call: ExpectedCall) -> None:
        while self.current.kind == "effect":
            effect = self.expect("effect")
            self.accept("newline")
            if effect.text.startswith("emit "):
                call.events.append(parse_event(effect.text[len("emit ") :], effect.line))
            else:
                call.other_effects.append(effect.text)


_EVENT = re.compile(r"^(<anonymous>|[A-Za-z_$][\w$]*\(.*?\))(?: from 0x([0-9a-fA-F]+))?(?::(.*))?$")


def parse_event(text: str, line: int) -> ExpectedEvent:
    """`Sig(types) [from 0xaddress]: #indexed, data, ...` as isoltest prints a log."""
    match = _EVENT.match(text.strip())
    if match is None:
        raise FormatError(f"line {line}: cannot read event {text!r}")
    signature = None if match.group(1) == "<anonymous>" else match.group(1)
    emitter = int(match.group(2), 16) if match.group(2) else None
    topics: list[bytes] = []
    data = b""
    for indexed, parameter in _event_values(match.group(3) or "", line):
        if indexed:
            topics.append(parameter.data)
        else:
            data += parameter.data
    return ExpectedEvent(signature, emitter, tuple(topics), data)


def _event_values(text: str, line: int) -> list[tuple[bool, Parameter]]:
    """Event values are words; `#` marks a topic (it is not a comment in a side effect)."""
    parser = ExpectationParser([(line, text)], effect=True)
    values: list[tuple[bool, Parameter]] = []
    while parser.current.kind != "eos":
        if values:
            parser.expect(",")
        indexed = parser.accept("indexed") is not None
        parameter = parser._parameter()
        if parameter is None or parameter.failure:
            raise FormatError(f"line {line}: cannot read event values {text!r}")
        values.append((indexed, parameter))
    return values
