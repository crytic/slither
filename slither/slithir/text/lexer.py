"""Tokenizer for the SlithIR textual format.

The format is line oriented: NEWLINE tokens separate declarations, block labels and
operations. Comments start with "//" and run to the end of the line.
"""

import json
import re
from dataclasses import dataclass
from enum import Enum

from slither.slithir.exceptions import SlithIRError


class TokenKind(Enum):
    NEWLINE = "newline"
    IDENT = "identifier"
    VAR = "variable"
    BLOCK = "block"
    NUMBER = "number"
    STRING = "string"
    PUNCT = "punctuation"
    EOF = "end of file"


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    text: str
    line: int
    column: int
    # Only for VAR tokens: the sigil ("%", "@", or "$" for IR variables) and the SSA index
    sigil: str = ""
    index: int | None = None


class IRTextSyntaxError(SlithIRError):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"line {line}, column {column}: {message}")
        self.line = line
        self.column = column


_IDENT = r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*"
_STRING = r'"(?:[^"\\\n]|\\.)*"'
_INDEX = r"(?:#(?P<index>[0-9]+))?"
_VAR_RE = re.compile(rf"(?P<sigil>[%@])(?:(?P<name>{_IDENT})|(?P<quoted>{_STRING})){_INDEX}")
# IR variables: %3 is TMP_3, %ref.3 is REF_3 and %tuple.3 is TUPLE_3. Solidity names cannot
# start with a digit, and a local named "ref.3" is quoted (%"ref.3")
_IR_VAR_RE = re.compile(
    rf"%(?:(?P<tmp>[0-9]+)|(?P<kind>ref|tuple)\.(?P<number>[0-9]+))(?![A-Za-z0-9_$.]){_INDEX}"
)
_IR_VAR_PREFIX = {"ref": "REF_", "tuple": "TUPLE_"}
_BLOCK_RE = re.compile(r"\^bb(?P<id>[0-9]+)")
_IDENT_RE = re.compile(_IDENT)
_NUMBER_RE = re.compile(r"-?[0-9]+")
_STRING_RE = re.compile(_STRING)
_SPACE_RE = re.compile(r"[ \t\r]+|//[^\n]*")
# Longest first; operations are named (slithir.add), so there are no operators
_PUNCTUATION = ["->", "::", "(", ")", "[", "]", "{", "}", "<", ">", ",", ":", "="]


def _decode_string(literal: str, line: int, column: int) -> str:
    try:
        value = json.loads(literal)
    except json.JSONDecodeError as error:
        raise IRTextSyntaxError(
            f"invalid string literal {literal}: {error}", line, column
        ) from error
    if not isinstance(value, str):
        raise IRTextSyntaxError(f"invalid string literal {literal}", line, column)
    return value


class Lexer:
    def __init__(self, text: str) -> None:
        self._text = text
        self._pos = 0
        self._line = 1
        self._line_start = 0

    def _column(self) -> int:
        return self._pos - self._line_start + 1

    def _token(
        self, kind: TokenKind, text: str, sigil: str = "", index: int | None = None
    ) -> Token:
        return Token(kind, text, self._line, self._column(), sigil, index)

    def _skip_space(self) -> None:
        while True:
            match = _SPACE_RE.match(self._text, self._pos)
            if not match:
                return
            self._pos = match.end()

    def _lex_var(self, regex: re.Pattern[str]) -> Token | None:
        match = regex.match(self._text, self._pos)
        if not match:
            return None
        name = match.group("name")
        if name is None:
            name = _decode_string(match.group("quoted"), self._line, self._column())
        index = match.group("index")
        token = self._token(
            TokenKind.VAR, name, match.group("sigil"), None if index is None else int(index)
        )
        self._pos = match.end()
        return token

    def _lex_ir_var(self) -> Token | None:
        match = _IR_VAR_RE.match(self._text, self._pos)
        if not match:
            return None
        if match.group("tmp") is not None:
            name = "TMP_" + match.group("tmp")
        else:
            name = _IR_VAR_PREFIX[match.group("kind")] + match.group("number")
        index = match.group("index")
        token = self._token(TokenKind.VAR, name, "$", None if index is None else int(index))
        self._pos = match.end()
        return token

    def _lex_block(self) -> Token | None:
        match = _BLOCK_RE.match(self._text, self._pos)
        if not match:
            return None
        token = self._token(TokenKind.BLOCK, match.group("id"))
        self._pos = match.end()
        return token

    def _lex_regex(self, regex: re.Pattern[str], kind: TokenKind) -> Token | None:
        match = regex.match(self._text, self._pos)
        if not match:
            return None
        text = match.group(0)
        if kind is TokenKind.STRING:
            text = _decode_string(text, self._line, self._column())
        token = self._token(kind, text)
        self._pos = match.end()
        return token

    def _lex_punct(self) -> Token | None:
        for punct in _PUNCTUATION:
            if self._text.startswith(punct, self._pos):
                token = self._token(TokenKind.PUNCT, punct)
                self._pos += len(punct)
                return token
        return None

    def _newline(self) -> Token:
        token = self._token(TokenKind.NEWLINE, "\n")
        self._pos += 1
        self._line += 1
        self._line_start = self._pos
        return token

    def _lex_word(self, char: str) -> Token | None:
        """The variable, number, string or identifier starting with char, if any."""
        if char == "%":
            return self._lex_ir_var() or self._lex_var(_VAR_RE)
        if char == "@":
            return self._lex_var(_VAR_RE)
        if char == "^":
            return self._lex_block()
        if char == "$":
            return self._lex_regex(_IDENT_RE, TokenKind.IDENT)
        if char.isdigit() or (char == "-" and self._text[self._pos + 1 : self._pos + 2].isdigit()):
            return self._lex_regex(_NUMBER_RE, TokenKind.NUMBER)
        if char == '"':
            return self._lex_regex(_STRING_RE, TokenKind.STRING)
        if char.isalpha() or char == "_":
            return self._lex_regex(_IDENT_RE, TokenKind.IDENT)
        return None

    def _next_token(self) -> Token:
        char = self._text[self._pos]
        if char == "\n":
            return self._newline()
        token = self._lex_word(char)
        if token is None:
            token = self._lex_punct()
        if token is None:
            raise IRTextSyntaxError(f"unexpected character {char!r}", self._line, self._column())
        return token

    def tokens(self) -> list[Token]:
        result: list[Token] = []
        while True:
            self._skip_space()
            if self._pos >= len(self._text):
                result.append(self._token(TokenKind.EOF, ""))
                return result
            result.append(self._next_token())


def tokenize(text: str) -> list[Token]:
    return Lexer(text).tokens()


def is_plain_identifier(name: str) -> bool:
    return _IDENT_RE.fullmatch(name) is not None and "." not in name


def quote_name(name: str) -> str:
    """Return the name as written after a sigil: bare if possible, JSON-quoted otherwise."""
    if is_plain_identifier(name):
        return name
    return json.dumps(name)
