"""Parse the SlithIR textual format into a syntax tree (slither.slithir.text.syntax)."""

from collections.abc import Callable
from typing import TypeVar

from slither.slithir.text.lexer import IRTextSyntaxError, Token, TokenKind, tokenize
from slither.slithir.text.printer import BINARY_MNEMONICS, NODE_KINDS, UNARY_MNEMONICS
from slither.slithir.text.syntax import (
    AliasSyntax,
    ArrayTypeSyntax,
    BuiltinVariable,
    ConstantSyntax,
    ContractSyntax,
    DeclarationRef,
    Declarations,
    DispatchSyntax,
    EnumSyntax,
    ErrorSyntax,
    EventSyntax,
    FileSyntax,
    FunctionAsType,
    FunctionOperand,
    FunctionRef,
    FunctionSyntax,
    FunctionTypeSyntax,
    ListOperand,
    LValueSyntax,
    MappingTypeSyntax,
    ModifierStatementSyntax,
    NamedType,
    NodeSyntax,
    NoneType,
    Operand,
    OperationSyntax,
    PragmaSyntax,
    RawType,
    SignatureOperand,
    SignatureRef,
    StateVariableSyntax,
    StructSyntax,
    UsingForSyntax,
    TupleTypeSyntax,
    TypeInformationSyntax,
    TypeOperand,
    ValueListSyntax,
    TypeSyntax,
    VariableDeclaration,
    VariableRef,
)

T = TypeVar("T")

DISPATCH_KINDS = {"virtual", "static", "super"}

DIALECT = "slithir."
LOCATIONS = {"memory", "storage", "calldata", "default", "transient", "reference_to_storage"}
# A declaration with no location although one is implied writes "none"
NO_LOCATION = "none"
VISIBILITIES = {"public", "external", "internal", "private"}
CONTRACT_KINDS = {"contract", "interface", "library"}
FUNCTION_FLAGS = {
    "view",
    "pure",
    "payable",
    "virtual",
    "shadowed",
    "shadows",
    "unimplemented",
    "unlisted",
    "implicit",
}
NODE_TYPES = {kind: node_type.name for node_type, kind in NODE_KINDS.items()}
BINARY_OPERATORS = {mnemonic: operator for operator, mnemonic in BINARY_MNEMONICS.items()}
UNARY_OPERATORS = {mnemonic: operator for operator, mnemonic in UNARY_MNEMONICS.items()}
SINGLE_OPERAND_OPCODES = {
    "assign": "ASSIGN",
    "length": "LENGTH",
    "codesize": "CODESIZE",
    "delete": "DELETE",
    "condition": "CONDITION",
    "init_array": "INIT_ARRAY",
    "index_range": "INDEX_RANGE",
    "send": "SEND",
    "transfer": "TRANSFER",
}
CALL_OPCODES = {
    "call.external": "HIGH_LEVEL_CALL",
    "call.library": "LIBRARY_CALL",
    "call.low_level": "LOW_LEVEL_CALL",
}
RESULT_KINDS = {"weak", "alias", "state"}
OPERAND_ATTRIBUTES = {"value", "gas", "salt", "default", "target", "start", "end"}
# Flags of operations, such as the options of Vyper's external calls
OPERATION_FLAGS = {"skip_contract_check", "no_revert_on_failure"}
TYPE_ATTRIBUTES = {"rtype", "returns", "ftype"}
TERMINATORS = {"br", "cond_br", "exit"}


class Parser:
    def __init__(self, text: str) -> None:
        self._tokens = tokenize(text)
        self._pos = 0
        self._operation_parsers = self._operation_parsers_by_mnemonic()

    ###############################################################################
    # region Token helpers
    ###############################################################################

    @property
    def _current(self) -> Token:
        return self._tokens[self._pos]

    def _peek(self, offset: int = 1) -> Token:
        return self._tokens[min(self._pos + offset, len(self._tokens) - 1)]

    def _error(self, message: str, token: Token | None = None) -> IRTextSyntaxError:
        token = token or self._current
        found = token.text if token.kind is not TokenKind.NEWLINE else "end of line"
        return IRTextSyntaxError(f"{message} (found {found!r})", token.line, token.column)

    def _advance(self) -> Token:
        token = self._current
        if token.kind is not TokenKind.EOF:
            self._pos += 1
        return token

    def _at(self, text: str) -> bool:
        token = self._current
        return token.kind in (TokenKind.PUNCT, TokenKind.IDENT) and token.text == text

    def _accept(self, text: str) -> bool:
        if self._at(text):
            self._advance()
            return True
        return False

    def _expect(self, text: str) -> Token:
        if not self._at(text):
            raise self._error(f"expected {text!r}")
        return self._advance()

    def _expect_kind(self, kind: TokenKind, what: str) -> Token:
        if self._current.kind is not kind:
            raise self._error(f"expected {what}")
        return self._advance()

    def _expect_word(self, words: set[str], what: str) -> str:
        token = self._current
        if token.kind is not TokenKind.IDENT or token.text not in words:
            raise self._error(f"expected {what} ({', '.join(sorted(words))})")
        return self._advance().text

    def _expect_int(self) -> int:
        return int(self._expect_kind(TokenKind.NUMBER, "an integer").text)

    def _expect_string(self, what: str) -> str:
        return self._expect_kind(TokenKind.STRING, what).text

    def _mnemonic(self) -> str | None:
        """The operation name of a "slithir.name" word, if the current token is one."""
        token = self._current
        if token.kind is TokenKind.IDENT and token.text.startswith(DIALECT):
            return token.text.removeprefix(DIALECT)
        return None

    def _symbol(self) -> str:
        """A declared name: @name or @"quoted name"."""
        token = self._current
        if token.kind is not TokenKind.VAR or token.sigil != "@" or token.index is not None:
            raise self._error("expected a @name")
        return self._advance().text

    def _name(self) -> str:
        """An enum value: an identifier or a quoted string."""
        token = self._current
        if token.kind in (TokenKind.IDENT, TokenKind.STRING):
            self._advance()
            return token.text
        raise self._error("expected a name")

    def _block(self) -> int:
        return int(self._expect_kind(TokenKind.BLOCK, "a ^bbN block").text)

    def _end_of_line(self) -> None:
        if self._current.kind is TokenKind.EOF:
            return
        self._expect_kind(TokenKind.NEWLINE, "end of line")
        self._skip_newlines()

    def _skip_newlines(self) -> None:
        while self._current.kind is TokenKind.NEWLINE:
            self._advance()

    def _comma_list(self, close: str, item: Callable[[], T]) -> list[T]:
        """Items separated by commas, up to (and consuming) the closing punctuation."""
        items: list[T] = []
        if self._accept(close):
            return items
        while True:
            items.append(item())
            if self._accept(close):
                return items
            self._expect(",")

    def _bracket_list(self, item: Callable[[], T]) -> list[T]:
        self._expect("[")
        return self._comma_list("]", item)

    def _attributes(self, handle: Callable[[str], None]) -> None:
        """An optional {key = value, flag} dictionary; handle parses the value of each key.

        A "{" followed by a name opens attributes; a body "{" ends its line.
        """
        if not self._at("{") or self._peek().kind is not TokenKind.IDENT:
            return
        self._advance()

        def attribute() -> None:
            key = self._expect_kind(TokenKind.IDENT, "an attribute name")
            if self._accept("="):
                handle(key.text)
            else:
                handle("flag:" + key.text)

        self._comma_list("}", attribute)

    def _unknown(self, key: str, what: str) -> IRTextSyntaxError:
        return self._error(f"unknown {what} attribute {key.removeprefix('flag:')!r}")

    # endregion
    ###############################################################################
    # region Types
    ###############################################################################

    def parse_type(self) -> TypeSyntax:
        result = self._base_type()
        while self._at("["):
            self._advance()
            if self._accept("max"):
                result = ArrayTypeSyntax(result, None, self._expect_int())
                self._expect("]")
                continue
            length = None if self._at("]") else self._expect_int()
            self._expect("]")
            result = ArrayTypeSyntax(result, length)
        return result

    def _type_list(self) -> tuple[TypeSyntax, ...]:
        self._expect("(")
        return tuple(self._comma_list(")", self.parse_type))

    def _function_type(self) -> FunctionTypeSyntax:
        params = self._type_list()
        visibility = "external" if self._accept("external") else "internal"
        mutability = "nonpayable"
        for candidate in ("pure", "view", "payable"):
            if self._accept(candidate):
                mutability = candidate
        returns: tuple[TypeSyntax, ...] = ()
        if self._at("->") and self._peek().text == "(":
            self._advance()
            returns = self._type_list()
        return FunctionTypeSyntax(params, returns, visibility, mutability)

    def _angle_types(self, count: int) -> list[TypeSyntax]:
        self._expect("<")
        types = [self.parse_type()]
        while len(types) < count:
            self._expect(",")
            types.append(self.parse_type())
        self._expect(">")
        return types

    def _keyword_type(self, keyword: str) -> TypeSyntax | None:
        if keyword == "none":
            return NoneType()
        if keyword == "mapping" and self._at("<"):
            key, value = self._angle_types(2)
            return MappingTypeSyntax(key, value)
        if keyword == "function" and self._at("("):
            return self._function_type()
        if keyword == "type" and self._at("<"):
            return TypeInformationSyntax(self._angle_types(1)[0])
        if keyword == "func":
            return FunctionAsType(self.function_ref())
        return None

    def _base_type(self) -> TypeSyntax:
        token = self._current
        if token.kind is TokenKind.STRING:
            self._advance()
            return RawType(token.text)
        if self._at("("):
            return TupleTypeSyntax(self._type_list())
        if token.kind is not TokenKind.IDENT:
            raise self._error("expected a type")
        self._advance()
        keyword_type = self._keyword_type(token.text)
        if keyword_type is not None:
            return keyword_type
        return NamedType(token.text, token.line)

    # endregion
    ###############################################################################
    # region References and operands
    ###############################################################################

    def function_ref(self) -> FunctionRef:
        """@[Contract[::Declarer].]scope*.name(param types)"""
        start = self._current
        parts = self._symbol().split(".")
        declarer: str | None = None
        if self._accept("::"):
            declarer_parts = self._expect_kind(TokenKind.IDENT, "the declaring contract").text
            declarer, *rest = declarer_parts.split(".")
            parts = parts + rest
        owner = parts[0] if len(parts) > 1 else None
        path = tuple(parts[1:] if len(parts) > 1 else parts)
        return FunctionRef(owner, declarer, path, self._type_list(), start.line)

    def _dispatch(self) -> DispatchSyntax:
        """kind @Target.f(types) from @Declarer"""
        line = self._current.line
        kind = self._expect_word(DISPATCH_KINDS, "a dispatch kind")
        target = self.function_ref()
        self._expect("from")
        return DispatchSyntax(kind, target, self._symbol(), line)

    def _dispatch_value(self) -> tuple[FunctionRef, DispatchSyntax | None]:
        """@F.f(types) -> site, or -> several (referred to by different sites)"""
        value = self.function_ref()
        self._expect("->")
        if self._accept("several"):
            return value, None
        return value, self._dispatch()

    def _signature_ref(self) -> SignatureRef:
        start = self._current
        owner, _, name = self._symbol().rpartition(".")
        return SignatureRef(owner or None, name, self._type_list(), start.line)

    def _variable_ref(self) -> VariableRef:
        token = self._expect_kind(TokenKind.VAR, "a variable")
        refers_to: tuple[Operand, ...] | None = None
        # %x#1{%p#2}: the storage aliases of an SSA local ({key ...} would be attributes)
        if token.sigil == "%" and token.index is not None and self._at("{"):
            if self._peek().kind is TokenKind.VAR:
                self._advance()
                refers_to = tuple(self._comma_list("}", self.parse_operand))
        return VariableRef(token.sigil, token.text, token.index, refers_to, token.line)

    def _constant(self, value: bool | int | str, line: int) -> ConstantSyntax:
        self._expect(":")
        type_name = self._expect_kind(TokenKind.IDENT, "the constant's type").text
        original: str | None = None
        subdenomination: str | None = None
        if self._accept("orig"):
            self._expect("(")
            original = self._expect_string("the original literal")
            if self._accept(","):
                subdenomination = self._expect_kind(TokenKind.IDENT, "a unit").text
            self._expect(")")
        return ConstantSyntax(value, type_name, original, subdenomination, line)

    def _keyword_operand(self, token: Token) -> Operand | None:
        keyword = token.text
        if keyword in ("contract", "struct", "enum"):
            return DeclarationRef(keyword, self._symbol(), token.line)
        if keyword == "solfn":
            return DeclarationRef(keyword, self._expect_string("a name"), token.line)
        if keyword == "func":
            return FunctionOperand(self.function_ref())
        if keyword in ("event", "error", "revert", "error_value"):
            return SignatureOperand(keyword, self._signature_ref())
        if keyword == "type":
            return TypeOperand(self.parse_type())
        return None

    def _identifier_operand(self) -> Operand:
        token = self._advance()
        if token.text in ("true", "false") and self._at(":"):
            return self._constant(token.text == "true", token.line)
        operand = self._keyword_operand(token)
        if operand is not None:
            return operand
        return BuiltinVariable(token.text, token.line)

    def parse_operand(self) -> Operand:
        token = self._current
        if token.kind is TokenKind.VAR:
            return self._variable_ref()
        if token.kind is TokenKind.NUMBER:
            self._advance()
            return self._constant(int(token.text), token.line)
        if token.kind is TokenKind.STRING:
            self._advance()
            return self._constant(token.text, token.line)
        if self._at("["):
            return ListOperand(tuple(self._bracket_list(self.parse_operand)))
        if token.kind is TokenKind.IDENT:
            return self._identifier_operand()
        raise self._error("expected an operand")

    def _arguments(self) -> list[Operand]:
        self._expect("(")
        return self._comma_list(")", self.parse_operand)

    # endregion
    ###############################################################################
    # region Operations
    ###############################################################################

    def _operation_attribute(self, op: OperationSyntax, key: str) -> None:
        if key in OPERAND_ATTRIBUTES:
            op.options[key] = self.parse_operand()
        elif key in TYPE_ATTRIBUTES:
            op.type = self.parse_type()
        elif key == "nargs":
            op.nargs = self._expect_int()
        elif key == "names":
            op.names = self._bracket_list(lambda: self._expect_string("a name"))
        elif key == "results":
            op.results = self._bracket_list(self._result)
        elif key == "call_id":
            op.call_id = self._expect_string("a call id")
        elif key == "dispatch":
            op.dispatch = self._dispatch()
        elif key in OPERATION_FLAGS:
            op.flags.add(key)
        elif key == "points_to" and op.lvalue is not None:
            op.lvalue.points_to = self.parse_operand()
        else:
            raise self._unknown(key, "operation")

    def _single_operand(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())

    def _operand_pair(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())
        self._expect(",")
        op.operands.append(self.parse_operand())

    def _subscript(self, op: OperationSyntax) -> None:
        """base[index] of index, base[n] of unpack."""
        op.operands.append(self.parse_operand())
        self._expect("[")
        if op.opcode == "UNPACK":
            op.number = self._expect_int()
        else:
            op.operands.append(self.parse_operand())
        self._expect("]")

    def _conversion(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())
        self._expect("to")
        op.type = self.parse_type()

    def _return_values(self, op: OperationSyntax) -> None:
        if self._current.kind in (TokenKind.NEWLINE, TokenKind.EOF):
            return
        op.operands.append(self.parse_operand())
        while self._accept(","):
            op.operands.append(self.parse_operand())

    def _result(self) -> tuple[str, ValueListSyntax]:
        """kind(previous, sources...), an SSA result"""
        kind = self._expect_kind(TokenKind.IDENT, "a result kind").text
        if kind not in RESULT_KINDS:
            raise self._unknown(kind, "result")
        values = ValueListSyntax(self._current.line)
        self._expect("(")
        self._comma_list(")", lambda: self._incoming_operand(values))
        return kind, values

    def _incoming_operand(self, op: ValueListSyntax) -> Operand:
        """A value from another function, appended to op.operands: "%n: type" for IR
        variables"""
        operand = self.parse_operand()
        position = len(op.operands)
        if isinstance(operand, VariableRef) and operand.sigil == "$" and self._accept(":"):
            op.operand_types[position] = self.parse_type()

            def attribute(key: str) -> None:
                if key != "points_to":
                    raise self._unknown(key, "value")
                op.operand_points_to[position] = self.parse_operand()

            self._attributes(attribute)
        op.operands.append(operand)
        return operand

    def _value_list(self) -> ValueListSyntax:
        """[v, ...]: values from other functions"""
        values = ValueListSyntax(self._current.line)
        self._bracket_list(lambda: self._incoming_operand(values))
        return values

    def _internal_call(self, op: OperationSyntax) -> None:
        op.operands.append(FunctionOperand(self.function_ref()))
        op.arguments = self._arguments()

    def _named_call(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())
        self._expect(",")
        op.name = self._expect_string("the called function's name")
        op.arguments = self._arguments()

    def _builtin_call(self, op: OperationSyntax) -> None:
        token = self._current
        if token.kind is TokenKind.STRING:
            self._advance()
            op.operands.append(DeclarationRef("solfn", token.text, token.line))
        else:
            op.operands.append(self.parse_operand())
        op.arguments = self._arguments()

    def _custom_error_call(self, op: OperationSyntax, kind: str) -> None:
        op.operands.append(SignatureOperand(kind, self._signature_ref()))
        op.arguments = self._arguments()

    def _callee_and_arguments(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())
        op.arguments = self._arguments()

    def _typed_new(self, op: OperationSyntax) -> None:
        op.type = self.parse_type()
        op.arguments = self._arguments()

    def _named_new(self, op: OperationSyntax) -> None:
        op.name = self._symbol()
        op.arguments = self._arguments()

    def _emit(self, op: OperationSyntax) -> None:
        op.name = self._expect_string("the event name")
        op.arguments = self._arguments()

    def _catch_kind(self, op: OperationSyntax) -> None:
        op.name = self._expect_kind(TokenKind.IDENT, "a catch clause kind").text

    def _no_operands(self, op: OperationSyntax) -> None:
        pass

    def _operation_parsers_by_mnemonic(
        self,
    ) -> dict[str, tuple[str, Callable[[OperationSyntax], None]]]:
        """The opcode of each mnemonic and the parser of what follows it."""
        parsers: dict[str, tuple[str, Callable[[OperationSyntax], None]]] = {
            mnemonic: (opcode, self._single_operand)
            for mnemonic, opcode in SINGLE_OPERAND_OPCODES.items()
        }
        parsers.update(dict.fromkeys(BINARY_OPERATORS, ("BINARY", self._operand_pair)))
        parsers.update(dict.fromkeys(UNARY_OPERATORS, ("UNARY", self._single_operand)))
        parsers.update({m: (opcode, self._named_call) for m, opcode in CALL_OPCODES.items()})
        parsers.update(
            {
                "index": ("INDEX", self._subscript),
                "unpack": ("UNPACK", self._subscript),
                "member": ("MEMBER", self._operand_pair),
                "convert": ("CONVERT", self._conversion),
                "return": ("RETURN", self._return_values),
                "emit": ("EMIT", self._emit),
                "call": ("INTERNAL_CALL", self._internal_call),
                "call.indirect": ("INTERNAL_DYNAMIC_CALL", self._callee_and_arguments),
                "call.builtin": ("SOLIDITY_CALL", self._builtin_call),
                "revert_error": ("SOLIDITY_CALL", lambda op: self._custom_error_call(op, "revert")),
                "error_value": (
                    "SOLIDITY_CALL",
                    lambda op: self._custom_error_call(op, "error_value"),
                ),
                "new_array": ("NEW_ARRAY", self._typed_new),
                "new_elementary": ("NEW_ELEMENTARY", self._typed_new),
                "new_contract": ("NEW_CONTRACT", self._named_new),
                "new_struct": ("NEW_STRUCT", self._named_new),
                "placeholder": ("PLACEHOLDER", self._no_operands),
                "catch": ("CATCH", self._catch_kind),
                "nop": ("NOP", self._no_operands),
            }
        )
        return parsers

    def parse_operation(self) -> OperationSyntax:
        """[lvalue, results... =] slithir.mnemonic ... [{attributes}] [: type]

        The names before "=" are the lvalue, then the SSA results; the results attribute
        gives the kind and values of each result, so the first name is the lvalue when there
        is one more name than results.
        """
        op = OperationSyntax(opcode="", line=self._current.line)
        names: list[VariableRef] = []
        if self._current.kind is TokenKind.VAR:
            names = [self._variable_ref()]
            while self._accept(","):
                names.append(self._variable_ref())
            op.lvalue = LValueSyntax(names[0], None, None)
            self._expect("=")
        mnemonic = self._mnemonic()
        parser = None if mnemonic is None else self._operation_parsers.get(mnemonic)
        if mnemonic is None or parser is None:
            raise self._error("expected an operation")
        self._advance()
        op.opcode, parse = parser
        op.operator = BINARY_OPERATORS.get(mnemonic) or UNARY_OPERATORS.get(mnemonic)
        parse(op)
        self._attributes(lambda key: self._operation_attribute(op, key.removeprefix("flag:")))
        self._split_results(op, names)
        if op.lvalue is not None and self._accept(":"):
            op.lvalue.type = self.parse_type()
        self._end_of_line()
        return op

    def _split_results(self, op: OperationSyntax, names: list[VariableRef]) -> None:
        if len(names) == len(op.results) + 1:
            op.result_refs = names[1:]
            return
        if len(names) != len(op.results):
            message = f"{len(names)} names before '=' for {len(op.results)} results"
            raise self._error(message)
        if op.lvalue is not None and op.lvalue.points_to is not None:
            raise self._error("points_to without an lvalue")
        op.lvalue = None
        op.result_refs = names

    # endregion
    ###############################################################################
    # region Blocks
    ###############################################################################

    def _block_attribute(self, node: NodeSyntax, key: str) -> None:
        if key in ("flag:checked", "flag:unchecked"):
            node.checked = key == "flag:checked"
        elif key in ("flag:yul", "flag:dead"):
            setattr(node, key.removeprefix("flag:"), True)
        elif key == "decl":
            node.declaration = self._variable_ref()
        elif key == "asm":
            node.inline_asm = self._expect_string("the assembly code")
        elif key == "entry_args":
            node.entry_args = self._bracket_list(self._value_list)
        elif key == "dispatch":
            node.dispatch_values = self._bracket_list(self._dispatch_value)
        elif key == "clause":
            node.clause_kind = self._expect_kind(TokenKind.IDENT, "a clause kind").text
            self._expect("(")
            node.clause_parameters = self._comma_list(")", self._optional_variable_ref)
        else:
            raise self._unknown(key, "block")

    def _block_label(self) -> NodeSyntax:
        """^bbN[(params)] kind [{attributes}]:"""
        start = self._current
        node_id = self._block()
        params = None
        types: list[TypeSyntax] = []
        if self._accept("("):
            params = self._comma_list(")", lambda: self._typed_parameter(types))
        kind = self._expect_kind(TokenKind.IDENT, "a block kind")
        if kind.text not in NODE_TYPES:
            raise self._error("unknown block kind", kind)
        node = NodeSyntax(node_id, NODE_TYPES[kind.text], start.line, block_params=params)
        node.block_param_types = types
        self._attributes(lambda key: self._block_attribute(node, key))
        self._expect(":")
        self._end_of_line()
        return node

    def _typed_parameter(self, types: list[TypeSyntax]) -> VariableRef:
        """%x#n: type, a block parameter"""
        ref = self._variable_ref()
        self._expect(":")
        types.append(self.parse_type())
        return ref

    def _successor(self, node: NodeSyntax) -> None:
        son = self._block()
        node.sons.append(son)
        if self._accept("("):
            node.jump_args[son] = self._comma_list(")", self._variable_ref)

    def _terminator(self, node: NodeSyntax, operations: list[OperationSyntax], name: str) -> None:
        """br ^a[(args)], ...; cond_br value, ^true, ^false (also the node's condition); exit"""
        line = self._advance().line
        if name == "cond_br":
            operations.append(OperationSyntax("CONDITION", line, operands=[self.parse_operand()]))
            self._expect(",")
        if name != "exit":
            self._successor(node)
            while self._accept(","):
                self._successor(node)
        self._end_of_line()

    def _optional_variable_ref(self) -> VariableRef | None:
        if self._accept("none"):
            return None
        return self._variable_ref()

    def _block_body(self, node: NodeSyntax) -> None:
        operations = node.irs
        while self._current.kind is not TokenKind.BLOCK and not self._at("}"):
            if self._at("ssa") and self._peek().text == ":":
                self._advance()
                self._advance()
                self._end_of_line()
                node.irs_ssa = []
                operations = node.irs_ssa
                continue
            mnemonic = self._mnemonic()
            if mnemonic in TERMINATORS:
                self._terminator(node, operations, mnemonic or "")
            else:
                operations.append(self.parse_operation())

    # endregion
    ###############################################################################
    # region Functions
    ###############################################################################

    def _declaration_attribute(self, declaration: VariableDeclaration, key: str) -> None:
        if key == "from_tuple":
            declaration.from_tuple = True
            if not self._accept("none"):
                declaration.tuple_index = self._expect_int()
        elif key == "flag:indexed":
            declaration.indexed = True
        else:
            raise self._unknown(key, "declaration")

    def _declaration(self) -> VariableDeclaration:
        """[%name:] type [location] [{from_tuple = n, indexed}]"""
        line = self._current.line
        name = ""
        if self._current.kind is TokenKind.VAR:
            name = self._advance().text
            self._expect(":")
        var_type = self.parse_type()
        location = None
        token = self._current
        if token.kind is TokenKind.IDENT and token.text in LOCATIONS | {NO_LOCATION}:
            location = self._advance().text
        declaration = VariableDeclaration(name, var_type, location, line)
        self._attributes(lambda key: self._declaration_attribute(declaration, key))
        return declaration

    def _declarations(self) -> list[VariableDeclaration]:
        self._expect("(")
        return self._comma_list(")", self._declaration)

    def _function_attribute(self, function: FunctionSyntax, key: str) -> None:
        flag = key.removeprefix("flag:")
        if key.startswith("flag:") and flag in FUNCTION_FLAGS:
            function.flags.add(flag)
        elif key in ("kind", "language"):
            setattr(function, key, self._expect_kind(TokenKind.IDENT, f"a function {key}").text)
        elif key == "scope":
            function.internal_scope = self._bracket_list(lambda: self._expect_string("a scope"))
        elif key == "from":
            function.declarer = self._symbol()
        elif key == "overrides":
            function.overrides = self._bracket_list(self._overridden)
        elif key == "entry":
            function.entry = None if self._accept("none") else self._block()
            function.explicit_entry = True
        else:
            raise self._unknown(key, "function")

    def _overridden(self) -> FunctionRef:
        """func @Base.f(types): a base function that a function overrides"""
        self._expect("func")
        return self.function_ref()

    def _modifier_statement_attribute(self, statement: ModifierStatementSyntax, key: str) -> None:
        if key == "entry":
            statement.entry = self._block()
        elif key == "nodes":
            statement.nodes = self._bracket_list(self._block)
        elif key == "flag:inheritance_list":
            statement.in_inheritance_list = True
        else:
            raise self._unknown(key, "modifier call")

    def _modifier_statement(self, kind: str, line: int) -> ModifierStatementSyntax:
        statement = ModifierStatementSyntax(kind, self.parse_operand(), -1, [], line)
        self._attributes(lambda key: self._modifier_statement_attribute(statement, key))
        return statement

    def _ssa_signature(self, function: FunctionSyntax) -> None:
        self._expect("(")
        function.ssa_parameters = self._comma_list(")", self._variable_ref)
        self._expect("->")
        self._expect("(")
        function.ssa_returns = self._comma_list(")", self._variable_ref)

    def _function_body_line(self, function: FunctionSyntax) -> None:
        token = self._current
        if token.kind is TokenKind.BLOCK:
            node = self._block_label()
            self._block_body(node)
            function.nodes.append(node)
            return
        word = self._mnemonic()
        self._advance()
        if word in ("var", "local"):
            target = function.variables if word == "var" else function.unlisted_variables
            target.append(self._declaration())
        elif word in ("modifier_call", "base_constructor_call"):
            function.modifier_statements.append(self._modifier_statement(word, token.line))
        elif word == "ssa_signature":
            self._ssa_signature(function)
        else:
            raise self._error("expected a declaration or a block", token)
        self._end_of_line()

    def parse_function(self) -> FunctionSyntax:
        """slithir.func|modifier [visibility] @name(params) [-> (returns)] [attributes {...}]"""
        keyword = self._advance()
        kind = "modifier" if keyword.text == DIALECT + "modifier" else "function"
        visibility = None
        if self._current.kind is TokenKind.IDENT and self._current.text in VISIBILITIES:
            visibility = self._advance().text
        name = self._symbol()
        parameters = self._declarations()
        returns = self._declarations() if self._accept("->") else []
        function = FunctionSyntax(kind, name, parameters, returns, keyword.line, visibility)
        if self._accept("attributes"):
            self._attributes(lambda key: self._function_attribute(function, key))
        if self._accept("{"):
            self._end_of_line()
            while not self._at("}"):
                self._function_body_line(function)
            self._expect("}")
        self._end_of_line()
        if not function.explicit_entry and function.nodes:
            function.entry = function.nodes[0].node_id
        return function

    # endregion
    ###############################################################################
    # region Declarations and contracts
    ###############################################################################

    def _real_name(self, what: str) -> str | None:
        """The optional {name = "..."} of a declaration the text names otherwise"""
        found: list[str] = []

        def attribute(key: str) -> None:
            if key != "name":
                raise self._unknown(key, what)
            found.append(self._expect_string(f"the {what}'s name"))

        self._attributes(attribute)
        return found[-1] if found else None

    def _enum(self, line: int) -> EnumSyntax:
        name = self._symbol()
        self._expect("(")
        enum = EnumSyntax(name, self._comma_list(")", self._name), line)
        enum.real_name = self._real_name("enum")
        return enum

    def _event(self, line: int) -> EventSyntax:
        event = EventSyntax(self._symbol(), self._declarations(), line)

        def attribute(key: str) -> None:
            if key != "flag:anonymous":
                raise self._unknown(key, "event")
            event.anonymous = True

        self._attributes(attribute)
        return event

    def _alias(self, line: int) -> AliasSyntax:
        name = self._symbol()
        self._expect("=")
        alias = AliasSyntax(name, self.parse_type(), line)
        alias.real_name = self._real_name("alias")
        return alias

    def _common_declaration(self, declarations: Declarations) -> bool:
        """Parse a type, struct, enum, event, error, function or modifier, if one starts here."""
        word = self._mnemonic()
        if word in ("func", "modifier"):
            declarations.functions.append(self.parse_function())
            return True
        if word not in ("alias", "struct", "enum", "event", "error"):
            return False
        line = self._advance().line
        if word == "alias":
            declarations.aliases.append(self._alias(line))
        elif word == "struct":
            struct = StructSyntax(self._symbol(), self._declarations(), line)
            struct.real_name = self._real_name("struct")
            declarations.structs.append(struct)
        elif word == "enum":
            declarations.enums.append(self._enum(line))
        elif word == "event":
            declarations.events.append(self._event(line))
        else:
            declarations.errors.append(ErrorSyntax(self._symbol(), self._declarations(), line))
        self._end_of_line()
        return True

    def _state_variable(self, line: int) -> StateVariableSyntax:
        """@name : type {visibility = v, constant, immutable, location = l}"""
        name = self._symbol()
        self._expect(":")
        variable = StateVariableSyntax(name, self.parse_type(), "", set(), None, line)

        def attribute(key: str) -> None:
            if key == "visibility":
                variable.visibility = self._expect_word(VISIBILITIES, "a visibility")
            elif key in ("flag:constant", "flag:immutable"):
                variable.flags.add(key.removeprefix("flag:"))
            elif key == "location":
                variable.location = self._expect_word(LOCATIONS, "a location")
            elif key == "value":
                variable.value = self._expect_int()
            else:
                raise self._unknown(key, "state variable")

        self._attributes(attribute)
        if not variable.visibility:
            raise self._error(f"state variable {name} needs a visibility")
        self._end_of_line()
        return variable

    def _contract_attribute(self, contract: ContractSyntax, key: str) -> None:
        if key == "flag:abstract":
            contract.abstract = True
        elif key == "name":
            contract.real_name = self._expect_string("the contract's name")
        elif key in ("bases", "linearized", "calls"):
            names = self._bracket_list(self._symbol)
            if key == "bases":
                contract.bases = names
            elif key == "linearized":
                contract.linearized = names
            else:
                contract.base_constructors_called = names
        elif key == "layout":
            contract.storage_layout = self._expect_int()
        elif key == "storage":
            contract.storage = self._bracket_list(self._symbol)
        else:
            raise self._unknown(key, "contract")

    def parse_contract(self) -> ContractSyntax:
        start = self._current
        kind = (self._mnemonic() or "").removeprefix(DIALECT)
        if kind not in CONTRACT_KINDS:
            raise self._error("expected a contract, a declaration or a function")
        self._advance()
        contract = ContractSyntax(self._symbol(), kind, start.line)
        self._attributes(lambda key: self._contract_attribute(contract, key))
        self._expect("{")
        self._end_of_line()
        while not self._at("}"):
            if self._common_declaration(contract.declarations):
                continue
            if self._mnemonic() != "state":
                raise self._error("expected a contract member")
            contract.state_variables.append(self._state_variable(self._advance().line))
        self._expect("}")
        self._end_of_line()
        return contract

    def _header(self) -> FileSyntax:
        """slithir.module {version = 1, language = solidity, compiler = "0.8.28", via_ir = true,
        ssa}"""
        self._skip_newlines()
        if self._mnemonic() != "module":
            raise self._error("expected slithir.module")
        self._advance()
        header = FileSyntax(0, "", "")

        def attribute(key: str) -> None:
            if key == "version":
                header.version = self._expect_int()
            elif key == "language":
                header.language = self._expect_kind(TokenKind.IDENT, "a language").text
            elif key == "compiler":
                header.compiler_version = self._expect_string("a compiler version")
            elif key == "via_ir":
                header.via_ir = self._expect_word({"true", "false"}, "a boolean") == "true"
            elif key == "flag:ssa":
                header.ssa = True
            else:
                raise self._unknown(key, "module")

        self._attributes(attribute)
        self._end_of_line()
        return header

    def parse_file(self) -> FileSyntax:
        result = self._header()
        while self._current.kind is not TokenKind.EOF:
            if self._common_declaration(result.declarations):
                continue
            if self._mnemonic() == "const":
                result.constants.append(self._constant_declaration())
                continue
            if self._mnemonic() == "pragma":
                line = self._advance().line
                literals = self._bracket_list(lambda: self._expect_string("a pragma literal"))
                result.pragmas.append(PragmaSyntax(literals, line))
                self._end_of_line()
                continue
            if self._mnemonic() == "using":
                result.usings.append(self._using_for())
                continue
            result.contracts.append(self.parse_contract())
        return result

    def _using_target(self) -> "tuple[str, str] | FunctionRef":
        """contract @L or func @f(T)"""
        if self._accept("func"):
            return self.function_ref()
        self._expect("contract")
        return ("contract", self._symbol())

    def _using_for(self) -> UsingForSyntax:
        """slithir.using [contract @L, func @f(T)] for T|any (any: `using L for *`)"""
        line = self._advance().line
        targets = self._bracket_list(self._using_target)
        self._expect("for")
        for_type = None if self._accept("any") else self.parse_type()
        self._end_of_line()
        return UsingForSyntax(targets, for_type, line)

    def _constant_declaration(self) -> VariableDeclaration:
        line = self._advance().line
        name = self._symbol()
        self._expect(":")
        declaration = VariableDeclaration(name, self.parse_type(), None, line)

        def attribute(key: str) -> None:
            if key == "name":
                declaration.real_name = self._expect_string("the constant's name")
            elif key == "value":
                declaration.value = self._expect_int()
            else:
                raise self._unknown(key, "constant")

        self._attributes(attribute)
        self._end_of_line()
        return declaration


def parse_text(text: str) -> FileSyntax:
    return Parser(text).parse_file()


def parse_function_ref(text: str, line: int) -> FunctionRef:
    """A function reference written without its @, as in C.g(uint256)"""
    parser = Parser("@" + text)
    ref = parser.function_ref()
    return FunctionRef(ref.owner, ref.declarer, ref.path, ref.params, line)
