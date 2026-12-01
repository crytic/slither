"""
The Yul AST of inline assembly from its source text, for solc < 0.6.

From solc 0.6 the AST gives inline assembly as a Yul AST; before, it gives only the text
(`operations`, reformatted) and the Solidity declarations its identifiers refer to, keyed by
the identifier's location. This parser reads the exact source of the assembly statement and
builds the dictionaries of solc's compact Yul AST (YulBlock, YulAssignment, ...), each with
the `src` of its text, so that the references bind as they do for solc >= 0.6.

It covers the functional style of Solidity 0.4 and 0.5 assembly, where a builtin without
arguments may be written without parentheses (`calldatasize`), and the aliases `sha3` and
`suicide`. Instructional style (bare opcodes as statements, labels, `jump`, stack
assignments `=: x`) has no Yul AST: `parse_assembly` returns None for it, and the statement
stays an assembly node without IR.
"""

import re
from dataclasses import dataclass
from typing import Any

from slither.solc_parsing.yul.evm_functions import builtins, function_args

JsonDict = dict[str, Any]

_TOKEN = re.compile(
    rb"""
    (?P<space>\s+|//[^\n]*|/\*.*?\*/)
    |(?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
    |(?P<hex>hex"[0-9a-fA-F]*"|hex'[0-9a-fA-F]*')
    |(?P<number>0x[0-9a-fA-F]+|[0-9]+)
    |(?P<name>[a-zA-Z_$][a-zA-Z0-9_$.]*)
    |(?P<punct>:=|->|=:|[{}(),:])
    """,
    re.VERBOSE | re.DOTALL,
)

_ALIASES = {"sha3": "keccak256", "suicide": "selfdestruct"}
_STACK_STYLE = re.compile(r"^(jump|jumpi|jumpdest|dup[0-9]+|swap[0-9]+|push[0-9]+)$")
_BUILTINS = frozenset(builtins)


class Unsupported(Exception):
    """Assembly the Yul AST cannot represent (instructional style)."""


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str
    start: int
    end: int


def _tokens(source: bytes, offset: int) -> list[_Token]:
    found: list[_Token] = []
    position = 0
    while position < len(source):
        match = _TOKEN.match(source, position)
        if match is None:
            # Not Yul: past the end of the block (see parse_assembly), or an error the parser
            # reports when it reaches the end of the tokens
            break
        kind = match.lastgroup
        assert kind is not None
        if kind != "space":
            text = match.group().decode("utf-8", errors="replace")
            found.append(_Token(kind, text, offset + match.start(), offset + match.end()))
        position = match.end()
    return found


class _Parser:
    def __init__(self, tokens: list[_Token], file_index: str) -> None:
        self._tokens = tokens
        self._position = 0
        self._file = file_index
        # The names a `let` or a function declares, per block: they shadow the builtins
        self._declared: list[set[str]] = []

    # region tokens

    def _peek(self, ahead: int = 0) -> _Token | None:
        index = self._position + ahead
        return self._tokens[index] if index < len(self._tokens) else None

    def _next(self) -> _Token:
        token = self._peek()
        if token is None:
            raise Unsupported("unexpected end of the assembly")
        self._position += 1
        return token

    def _expect(self, text: str) -> _Token:
        token = self._next()
        if token.text != text:
            raise Unsupported(f"expected {text!r}, found {token.text!r} at byte {token.start}")
        return token

    def _at(self, text: str) -> bool:
        token = self._peek()
        return token is not None and token.text == text

    def _src(self, start: int, end: int) -> str:
        return f"{start}:{end - start}:{self._file}"

    def _end(self) -> int:
        return self._tokens[self._position - 1].end

    def _declare(self, name: str) -> None:
        self._declared[-1].add(name)

    def _is_declared(self, name: str) -> bool:
        return any(name in names for names in self._declared)

    # endregion
    # region statements

    def block(self) -> JsonDict:
        start = self._expect("{").start
        self._declared.append(set())
        statements = []
        while not self._at("}"):
            statements.append(self._statement())
        self._declared.pop()
        self._expect("}")
        return {
            "nodeType": "YulBlock",
            "src": self._src(start, self._end()),
            "statements": statements,
        }

    def _statement(self) -> JsonDict:
        token = self._peek()
        assert token is not None
        if token.text == "{":
            return self.block()
        keyword = {
            "let": self._let,
            "function": self._function,
            "if": self._if,
            "switch": self._switch,
            "for": self._for,
        }.get(token.text)
        if keyword is not None and token.kind == "name":
            return keyword()
        if token.text in ("break", "continue", "leave") and token.kind == "name":
            self._next()
            node = {"break": "YulBreak", "continue": "YulContinue", "leave": "YulLeave"}
            return {"nodeType": node[token.text], "src": self._src(token.start, token.end)}
        if token.kind == "name":
            following = self._peek(1)
            if following is not None and following.text in (":=", ","):
                return self._assignment()
            if following is not None and following.text == ":":
                raise Unsupported(f"label {token.text} at byte {token.start}")
        if token.text == "=:":
            raise Unsupported(f"stack assignment at byte {token.start}")
        expression = self._expression()
        if expression["nodeType"] != "YulFunctionCall":
            raise Unsupported(f"an expression as a statement at byte {token.start}")
        return {
            "nodeType": "YulExpressionStatement",
            "src": expression["src"],
            "expression": expression,
        }

    def _typed_names(self) -> list[JsonDict]:
        names = [self._typed_name()]
        while self._at(","):
            self._next()
            names.append(self._typed_name())
        return names

    def _typed_name(self) -> JsonDict:
        token = self._next()
        if token.kind != "name":
            raise Unsupported(f"expected a name at byte {token.start}")
        end = token.end
        if self._at(":"):
            self._next()
            end = self._next().end
        return {
            "nodeType": "YulTypedName",
            "src": self._src(token.start, end),
            "name": token.text,
            "type": "",
        }

    def _let(self) -> JsonDict:
        start = self._next().start
        variables = self._typed_names()
        value = None
        if self._at(":="):
            self._next()
            value = self._expression()
        for variable in variables:
            self._declare(variable["name"])
        node: JsonDict = {
            "nodeType": "YulVariableDeclaration",
            "src": self._src(start, self._end()),
            "variables": variables,
        }
        if value is not None:
            node["value"] = value
        return node

    def _function(self) -> JsonDict:
        start = self._next().start
        name = self._next()
        if name.kind != "name":
            raise Unsupported(f"expected a function name at byte {name.start}")
        self._declare(name.text)
        self._expect("(")
        parameters = [] if self._at(")") else self._typed_names()
        self._expect(")")
        returns: list[JsonDict] = []
        if self._at("->"):
            self._next()
            returns = self._typed_names()
        # The parameters and returns are declared in the body
        self._declared.append({p["name"] for p in [*parameters, *returns]})
        body = self.block()
        self._declared.pop()
        node: JsonDict = {
            "nodeType": "YulFunctionDefinition",
            "src": self._src(start, self._end()),
            "name": name.text,
            "body": body,
        }
        if parameters:
            node["parameters"] = parameters
        if returns:
            node["returnVariables"] = returns
        return node

    def _if(self) -> JsonDict:
        start = self._next().start
        condition = self._expression()
        body = self.block()
        return {
            "nodeType": "YulIf",
            "src": self._src(start, self._end()),
            "condition": condition,
            "body": body,
        }

    def _switch(self) -> JsonDict:
        start = self._next().start
        expression = self._expression()
        cases = []
        while self._at("case") or self._at("default"):
            token = self._next()
            value: JsonDict | str = "default"
            if token.text == "case":
                value = self._literal()
            body = self.block()
            cases.append(
                {
                    "nodeType": "YulCase",
                    "src": self._src(token.start, self._end()),
                    "value": value,
                    "body": body,
                }
            )
        if not cases:
            raise Unsupported(f"switch without cases at byte {start}")
        return {
            "nodeType": "YulSwitch",
            "src": self._src(start, self._end()),
            "expression": expression,
            "cases": cases,
        }

    def _for(self) -> JsonDict:
        start = self._next().start
        # The initializer's declarations are visible in the condition, post and body
        self._declared.append(set())
        pre = self._block_in_scope()
        condition = self._expression()
        post = self.block()
        body = self.block()
        self._declared.pop()
        return {
            "nodeType": "YulForLoop",
            "src": self._src(start, self._end()),
            "pre": pre,
            "condition": condition,
            "post": post,
            "body": body,
        }

    def _block_in_scope(self) -> JsonDict:
        """A block whose declarations stay visible after it (a for loop's initializer)."""
        start = self._expect("{").start
        statements = []
        while not self._at("}"):
            statements.append(self._statement())
        self._expect("}")
        return {
            "nodeType": "YulBlock",
            "src": self._src(start, self._end()),
            "statements": statements,
        }

    def _assignment(self) -> JsonDict:
        first = self._peek()
        assert first is not None
        names = [self._identifier(self._next())]
        while self._at(","):
            self._next()
            names.append(self._identifier(self._next()))
        self._expect(":=")
        value = self._expression()
        return {
            "nodeType": "YulAssignment",
            "src": self._src(first.start, self._end()),
            "variableNames": names,
            "value": value,
        }

    # endregion
    # region expressions

    def _expression(self) -> JsonDict:
        token = self._peek()
        if token is None:
            raise Unsupported("unexpected end of the assembly")
        if token.kind in ("number", "string", "hex") or token.text in ("true", "false"):
            return self._literal()
        if token.kind != "name":
            raise Unsupported(f"unexpected {token.text!r} at byte {token.start}")
        self._next()
        name = _ALIASES.get(token.text, token.text)
        if _STACK_STYLE.match(name):
            raise Unsupported(f"{name} at byte {token.start}")
        if self._at("("):
            self._next()
            arguments = []
            while not self._at(")"):
                arguments.append(self._expression())
                if not self._at(")"):
                    self._expect(",")
            self._expect(")")
            return self._call(token, name, arguments)
        if name in _BUILTINS and not self._is_declared(token.text) and "." not in token.text:
            if function_args.get(name, [0])[0] != 0:
                # An opcode taking its arguments from the stack
                raise Unsupported(f"{name} without arguments at byte {token.start}")
            return self._call(token, name, [])
        return self._identifier(token)

    def _call(self, token: _Token, name: str, arguments: list[JsonDict]) -> JsonDict:
        callee = {
            "nodeType": "YulIdentifier",
            "src": self._src(token.start, token.end),
            "name": name,
        }
        return {
            "nodeType": "YulFunctionCall",
            "src": self._src(token.start, self._end()),
            "functionName": callee,
            "arguments": arguments,
        }

    def _identifier(self, token: _Token) -> JsonDict:
        if token.kind != "name":
            raise Unsupported(f"expected a name at byte {token.start}")
        return {
            "nodeType": "YulIdentifier",
            "src": self._src(token.start, token.end),
            "name": token.text,
        }

    def _literal(self) -> JsonDict:
        token = self._next()
        src = self._src(token.start, token.end)
        if token.kind == "number":
            return {
                "nodeType": "YulLiteral",
                "src": src,
                "kind": "number",
                "value": token.text,
                "type": "",
            }
        if token.text in ("true", "false"):
            return {
                "nodeType": "YulLiteral",
                "src": src,
                "kind": "bool",
                "value": token.text,
                "type": "",
            }
        if token.kind == "string":
            value = token.text[1:-1]
            return {
                "nodeType": "YulLiteral",
                "src": src,
                "kind": "string",
                "value": value,
                "type": "",
            }
        if token.kind == "hex":
            return {
                "nodeType": "YulLiteral",
                "src": src,
                "kind": "string",
                "hexValue": token.text[4:-1],
                "type": "",
            }
        raise Unsupported(f"expected a literal at byte {token.start}")

    # endregion


def parse_assembly(source: bytes, src: str) -> JsonDict | None:
    """The Yul block of the inline assembly statement at src (start:length:file, in bytes) of
    source, the file's bytes; None if it is not in functional style."""
    start, length, file_index = src.split(":")
    begin = int(start)
    text = source[begin : begin + int(length)]
    try:
        tokens = _tokens(text, begin)
        # assembly ["evmasm"] { ... }
        position = 1 if tokens and tokens[0].text == "assembly" else 0
        if position < len(tokens) and tokens[position].kind == "string":
            position += 1
        # solc < 0.5 locates some assembly statements past their end: the block ends them
        block = _Parser(tokens[position:], file_index).block()
    except Unsupported:
        return None
    return block
