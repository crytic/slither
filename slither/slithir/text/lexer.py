"""Tokenizer for the SlithIR textual format.

The format is line oriented: NEWLINE tokens separate declarations, node headers and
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
    # Only for VAR tokens: the sigil ("%", "@" or "$") and the SSA index, if any
    sigil: str = ""
    index: int | None = None


class IRTextSyntaxError(SlithIRError):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"line {line}, column {column}: {message}")
        self.line = line
        self.column = column


_IDENT = r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*"
_STRING = r'"(?:[^"\\\n]|\\.)*"'
_VAR_RE = re.compile(rf"([%@$])(?:({_IDENT})|({_STRING}))(?:#([0-9]+))?")
_IDENT_RE = re.compile(_IDENT)
_NUMBER_RE = re.compile(r"-?[0-9]+")
_STRING_RE = re.compile(_STRING)
_SPACE_RE = re.compile(r"[ \t\r]+|//[^\n]*")
# Longest operators first
_PUNCTUATION = [
    "**",
    "<<",
    ">>",
    "<=",
    ">=",
    "==",
    "!=",
    "&&",
    "||",
    "->",
    "=>",
    "+",
    "-",
    "*",
    "/",
    "%",
    "&",
    "^",
    "|",
    "<",
    ">",
    "!",
    "~",
    "(",
    ")",
    "[",
    "]",
    "{",
    "}",
    ",",
    ":",
    "=",
]


def _decode_string(literal: str, line: int, column: int) -> str:
    try:
        value = json.loads(literal)
    except json.JSONDecodeError as error:
        raise IRTextSyntaxError(f"invalid string literal {literal}: {error}", line, column)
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

    def _lex_var(self) -> Token | None:
        match = _VAR_RE.match(self._text, self._pos)
        if not match:
            return None
        name = match.group(2)
        if name is None:
            name = _decode_string(match.group(3), self._line, self._column())
        index = int(match.group(4)) if match.group(4) is not None else None
        token = self._token(TokenKind.VAR, name, match.group(1), index)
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

    def _next_token(self) -> Token:
        char = self._text[self._pos]
        if char == "\n":
            return self._newline()
        token: Token | None = None
        if char in "%@$":
            token = self._lex_var()
        elif char.isdigit() or (
            char == "-" and self._text[self._pos + 1 : self._pos + 2].isdigit()
        ):
            token = self._lex_regex(_NUMBER_RE, TokenKind.NUMBER)
        elif char == '"':
            token = self._lex_regex(_STRING_RE, TokenKind.STRING)
        elif char.isalpha() or char == "_":
            token = self._lex_regex(_IDENT_RE, TokenKind.IDENT)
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
