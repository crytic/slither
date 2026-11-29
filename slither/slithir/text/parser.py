"""Parse the SlithIR textual format into a syntax tree (slither.slithir.text.syntax)."""

from collections.abc import Callable
from typing import TypeVar

from slither.slithir.text.lexer import IRTextSyntaxError, Token, TokenKind, tokenize
from slither.slithir.text.syntax import (
    AliasSyntax,
    ArrayTypeSyntax,
    BuiltinVariable,
    ConstantSyntax,
    ContractSyntax,
    DeclarationRef,
    Declarations,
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
    RawType,
    SignatureOperand,
    SignatureRef,
    StateVariableSyntax,
    StructSyntax,
    TupleTypeSyntax,
    TypeInformationSyntax,
    TypeOperand,
    TypeSyntax,
    VariableDeclaration,
    VariableRef,
)

T = TypeVar("T")

LOCATIONS = {"memory", "storage", "calldata", "default", "transient", "reference_to_storage"}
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
BINARY_OPERATORS = {
    "**", "*", "/", "%", "+", "-", "<<", ">>", "&", "^", "|",
    "<", ">", "<=", ">=", "==", "!=", "&&", "||",
}  # fmt: skip
UNARY_OPERATORS = {"!", "~"}
CALL_OPCODES = {
    "INTERNAL_CALL",
    "INTERNAL_DYNAMIC_CALL",
    "HIGH_LEVEL_CALL",
    "LIBRARY_CALL",
    "LOW_LEVEL_CALL",
    "SOLIDITY_CALL",
    "NEW_ARRAY",
    "NEW_CONTRACT",
    "NEW_STRUCT",
    "NEW_ELEMENTARY",
    "EMIT",
}
SINGLE_OPERAND_OPCODES = {
    "SEND",
    "TRANSFER",
    "UNPACK",
    "ASSIGN",
    "LENGTH",
    "CODESIZE",
    "DELETE",
    "CONDITION",
    "INIT_ARRAY",
    "INDEX_RANGE",
}
PAIR_OPCODES = {"INDEX", "MEMBER"}
OPERAND_OPTIONS = {"value", "gas", "salt", "target", "base", "start", "end"}
TYPE_OPTIONS = {"type_call", "rtype", "returns", "ftype"}
NUMBER_OPTIONS = {"nargs", "callee", "index"}


class Parser:
    def __init__(self, text: str) -> None:
        self._tokens = tokenize(text)
        self._pos = 0
        self._operation_parsers = self._operation_parsers_by_opcode()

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

    def _name(self) -> str:
        """A declaration name: an identifier or a quoted string."""
        token = self._current
        if token.kind in (TokenKind.IDENT, TokenKind.STRING):
            self._advance()
            return token.text
        raise self._error("expected a name")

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

    def _int_list(self) -> list[int]:
        self._expect("(")
        return [int(x) for x in self._comma_list(")", self._expect_int)]

    def _string_list(self) -> list[str]:
        self._expect("(")
        values = self._comma_list(")", lambda: self._expect_kind(TokenKind.STRING, "a string"))
        return [token.text for token in values]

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
        returns: tuple[TypeSyntax, ...] = ()
        if self._at("returns") and self._peek().text == "(":
            self._advance()
            returns = self._type_list()
        return FunctionTypeSyntax(params, returns, visibility)

    def _keyword_type(self, keyword: str) -> TypeSyntax | None:
        if keyword == "none":
            return NoneType()
        if keyword == "mapping":
            self._expect("(")
            key = self.parse_type()
            self._expect("=>")
            value = self.parse_type()
            self._expect(")")
            return MappingTypeSyntax(key, value)
        if keyword == "function" and self._at("("):
            return self._function_type()
        if keyword == "type" and self._at("("):
            self._advance()
            inner = self.parse_type()
            self._expect(")")
            return TypeInformationSyntax(inner)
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
        start = self._expect_kind(TokenKind.IDENT, "a function reference")
        declarer: str | None = None
        parts = start.text.split(".")
        if self._accept(":"):
            declarer_token = self._expect_kind(TokenKind.IDENT, "the declaring contract")
            declarer_parts = declarer_token.text.split(".")
            declarer = declarer_parts[0]
            parts = parts + declarer_parts[1:]
        owner = parts[0] if len(parts) > 1 else None
        path = tuple(parts[1:] if len(parts) > 1 else parts)
        params = self._type_list()
        return FunctionRef(owner, declarer, path, params, start.line)

    def _signature_ref(self) -> SignatureRef:
        start = self._expect_kind(TokenKind.IDENT, "an event or error reference")
        owner, _, name = start.text.rpartition(".")
        params = self._type_list()
        return SignatureRef(owner or None, name, params, start.line)

    def _variable_ref(self) -> VariableRef:
        token = self._advance()
        refers_to: tuple[Operand, ...] | None = None
        if token.sigil == "%" and token.index is not None and self._at("{"):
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
            original = self._expect_kind(TokenKind.STRING, "the original literal").text
            if self._accept(","):
                subdenomination = self._expect_kind(TokenKind.IDENT, "a unit").text
            self._expect(")")
        return ConstantSyntax(value, type_name, original, subdenomination, line)

    def _keyword_operand(self, token: Token) -> Operand | None:
        keyword = token.text
        if keyword in ("contract", "struct", "enum"):
            return DeclarationRef(
                keyword, self._expect_kind(TokenKind.IDENT, "a name").text, token.line
            )
        if keyword in ("solfn", "import"):
            return DeclarationRef(
                keyword, self._expect_kind(TokenKind.STRING, "a name").text, token.line
            )
        if keyword == "func":
            return FunctionOperand(self.function_ref())
        if keyword in ("event", "error", "revert", "errorvalue"):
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
            self._advance()
            return ListOperand(tuple(self._comma_list("]", self.parse_operand)))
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

    def _lvalue(self) -> LValueSyntax:
        variable = self._variable_ref()
        lvalue_type: TypeSyntax | None = None
        points_to: Operand | None = None
        if self._accept(":"):
            lvalue_type = self.parse_type()
        if self._accept("->"):
            points_to = self.parse_operand()
        return LValueSyntax(variable, lvalue_type, points_to)

    def _type_option(self, op: OperationSyntax, key: str) -> None:
        parsed = self.parse_type()
        if key == "type_call":
            op.type_call = parsed
        else:
            op.type = parsed

    def _number_option(self, op: OperationSyntax, key: str) -> None:
        if key == "callee" and self._accept("none"):
            op.no_callee = True
        elif key == "nargs":
            op.nargs = self._expect_int()
        else:
            op.number = self._expect_int()

    def _option(self, op: OperationSyntax, key: str) -> None:
        if key in OPERAND_OPTIONS:
            op.options[key] = self.parse_operand()
        elif key in TYPE_OPTIONS:
            self._type_option(op, key)
        elif key in NUMBER_OPTIONS:
            self._number_option(op, key)
        elif key == "names":
            op.names = self._string_list()
        elif key == "nodes":
            op.nodes = self._int_list()
        elif key == "call_id":
            op.call_id = self._expect_kind(TokenKind.STRING, "a call id").text
        else:
            raise self._error(f"unknown option {key!r}")

    def _options(self, op: OperationSyntax) -> None:
        while self._current.kind is TokenKind.IDENT:
            key = self._advance().text
            self._option(op, key)

    def _call(self, op: OperationSyntax) -> None:
        opcode = op.opcode
        if opcode == "INTERNAL_CALL":
            op.operands.append(FunctionOperand(self.function_ref()))
        elif opcode in ("HIGH_LEVEL_CALL", "LIBRARY_CALL", "LOW_LEVEL_CALL"):
            op.operands.append(self.parse_operand())
            op.name = self._expect_kind(TokenKind.STRING, "the called function's name").text
        elif opcode in ("NEW_ARRAY", "NEW_ELEMENTARY"):
            op.type = self.parse_type()
        elif opcode in ("NEW_CONTRACT", "NEW_STRUCT"):
            op.name = self._expect_kind(TokenKind.IDENT, "a contract or structure").text
        elif opcode == "EMIT":
            op.name = self._expect_kind(TokenKind.STRING, "the event name").text
        else:
            op.operands.append(self.parse_operand())
        op.arguments = self._arguments()

    def _single_operand(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())

    def _operand_pair(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())
        self._expect(",")
        op.operands.append(self.parse_operand())

    def _conversion(self, op: OperationSyntax) -> None:
        op.operands.append(self.parse_operand())
        self._expect("to")
        op.type = self.parse_type()

    def _return_values(self, op: OperationSyntax) -> None:
        if self._current.kind is TokenKind.NEWLINE:
            return
        op.operands.append(self.parse_operand())
        while self._accept(","):
            op.operands.append(self.parse_operand())

    def _phi_operands(self, op: OperationSyntax) -> None:
        self._expect("(")
        self._comma_list(")", lambda: self._phi_operand(op))

    def _no_operands(self, op: OperationSyntax) -> None:
        pass

    def _catch_kind(self, op: OperationSyntax) -> None:
        op.name = self._expect_kind(TokenKind.IDENT, "a catch clause kind").text

    def _operation_parsers_by_opcode(self) -> dict[str, Callable[[OperationSyntax], None]]:
        """What follows each opcode, before the options."""
        parsers: dict[str, Callable[[OperationSyntax], None]] = dict.fromkeys(
            CALL_OPCODES, self._call
        )
        parsers.update(dict.fromkeys(SINGLE_OPERAND_OPCODES, self._single_operand))
        parsers.update(dict.fromkeys(PAIR_OPCODES, self._operand_pair))
        parsers.update(dict.fromkeys(("PHI", "PHI_CALLBACK"), self._phi_operands))
        parsers.update(
            {
                "CONVERT": self._conversion,
                "RETURN": self._return_values,
                "CATCH": self._catch_kind,
                "NOP": self._no_operands,
            }
        )
        return parsers

    def _keyword_operation(self, op: OperationSyntax) -> None:
        parse = self._operation_parsers.get(op.opcode)
        if parse is None:
            raise self._error(f"unknown operation {op.opcode}")
        parse(op)
        self._options(op)

    def _expression_operation(self, op: OperationSyntax) -> None:
        if self._current.kind is TokenKind.PUNCT and self._current.text in UNARY_OPERATORS:
            op.opcode = "UNARY"
            op.operator = self._advance().text
            op.operands.append(self.parse_operand())
            return
        op.opcode = "BINARY"
        op.operands.append(self.parse_operand())
        token = self._current
        if token.kind is not TokenKind.PUNCT or token.text not in BINARY_OPERATORS:
            raise self._error("expected a binary operator")
        op.operator = self._advance().text
        op.operands.append(self.parse_operand())

    def _at_opcode(self) -> bool:
        """An upper case word starts an operation, unless it is a Solidity variable such as
        ZERO_ADDRESS on the left of a binary operator."""
        token = self._current
        if token.kind is not TokenKind.IDENT or not token.text.isupper():
            return False
        following = self._peek()
        return following.kind is not TokenKind.PUNCT or following.text not in BINARY_OPERATORS

    def parse_operation(self) -> OperationSyntax:
        op = OperationSyntax(opcode="", line=self._current.line)
        if self._current.kind is TokenKind.VAR:
            op.lvalue = self._lvalue()
            self._expect("=")
        if self._at_opcode():
            op.opcode = self._advance().text
            self._keyword_operation(op)
        else:
            self._expression_operation(op)
        self._end_of_line()
        return op

    # endregion
    ###############################################################################
    # region Functions
    ###############################################################################

    def _declaration(self) -> VariableDeclaration:
        line = self._current.line
        name = ""
        if self._current.kind is TokenKind.VAR:
            name = self._advance().text
            self._expect(":")
        var_type = self.parse_type()
        location = None
        if self._current.kind is TokenKind.IDENT and self._current.text in LOCATIONS:
            location = self._advance().text
        declaration = VariableDeclaration(name, var_type, location, line)
        if self._accept("from_tuple"):
            declaration.from_tuple = True
            if not self._accept("none"):
                declaration.tuple_index = self._expect_int()
        declaration.indexed = self._accept("indexed")
        return declaration

    def _declarations(self) -> list[VariableDeclaration]:
        self._expect("(")
        return self._comma_list(")", self._declaration)

    def _function_attribute(self, function: FunctionSyntax, word: str) -> None:
        if word in VISIBILITIES:
            function.visibility = word
        elif word in FUNCTION_FLAGS:
            function.flags.add(word)
        elif word == "kind":
            function.kind = self._expect_kind(TokenKind.IDENT, "a function kind").text
        elif word == "language":
            function.language = self._expect_kind(TokenKind.IDENT, "a language").text
        elif word == "scope":
            function.internal_scope = self._string_list()
        elif word == "from":
            function.declarer = self._expect_kind(TokenKind.IDENT, "a contract").text
        elif word == "returns" and not function.returns:
            # The printer writes returns right after the parameters; accept it anywhere
            function.returns = self._declarations()
        else:
            raise self._error(f"unknown function attribute {word!r}")

    def _node_attribute(self, node: NodeSyntax, word: str) -> None:
        if word in ("checked", "unchecked"):
            node.checked = word == "checked"
        elif word in ("yul", "dead"):
            setattr(node, word, True)
        elif word == "decl":
            node.declaration = self._variable_ref()
        elif word == "asm":
            node.inline_asm = self._expect_kind(TokenKind.STRING, "the assembly code").text
        elif word == "clause":
            node.clause_kind = self._expect_kind(TokenKind.IDENT, "a clause kind").text
            self._expect("(")
            node.clause_parameters = self._comma_list(")", self._optional_variable_ref)
        elif word == "params":
            self._expect("(")
            node.block_params = self._comma_list(")", self._variable_ref)
        else:
            raise self._error(f"unknown node attribute {word!r}")

    def _node(self) -> NodeSyntax:
        start = self._expect("node")
        node = NodeSyntax(
            self._expect_int(), self._expect_kind(TokenKind.IDENT, "a node type").text, start.line
        )
        while self._current.kind is TokenKind.IDENT:
            self._node_attribute(node, self._advance().text)
        if self._accept("->"):
            self._son(node)
            while self._accept(","):
                self._son(node)
        self._end_of_line()
        self._node_operations(node)
        return node

    def _phi_operand(self, op: OperationSyntax) -> Operand:
        """An operand of a PHI, appended to op.operands: "$TMP_n: type" for IR variables"""
        operand = self.parse_operand()
        if isinstance(operand, VariableRef) and operand.sigil == "$" and self._accept(":"):
            op.operand_types[len(op.operands)] = self.parse_type()
        op.operands.append(operand)
        return operand

    def _son(self, node: NodeSyntax) -> None:
        son = self._expect_int()
        node.sons.append(son)
        if self._accept("args"):
            self._expect("(")
            node.jump_args[son] = self._comma_list(")", self._variable_ref)

    def _optional_variable_ref(self) -> VariableRef | None:
        if self._accept("none"):
            return None
        return self._variable_ref()

    def _node_operations(self, node: NodeSyntax) -> None:
        target = node.irs
        while not self._at("node") and not self._at("}"):
            if self._accept("ssa"):
                self._end_of_line()
                node.irs_ssa = []
                target = node.irs_ssa
                continue
            target.append(self.parse_operation())

    def _modifier_statement(self, kind: str, line: int) -> ModifierStatementSyntax:
        target = self.parse_operand()
        self._expect("entry")
        entry = self._expect_int()
        self._expect("nodes")
        statement = ModifierStatementSyntax(kind, target, entry, self._int_list(), line)
        statement.in_inheritance_list = self._accept("inheritance_list")
        return statement

    def _ssa_signature(self, function: FunctionSyntax) -> None:
        self._expect("(")
        function.ssa_parameters = self._comma_list(")", self._variable_ref)
        self._expect("returns")
        self._expect("(")
        function.ssa_returns = self._comma_list(")", self._variable_ref)

    def _function_body_line(self, function: FunctionSyntax) -> None:
        token = self._current
        word = token.text if token.kind is TokenKind.IDENT else ""
        if word == "node":
            function.nodes.append(self._node())
            return
        self._advance()
        if word == "var":
            function.variables.append(self._declaration())
        elif word == "local":
            function.unlisted_variables.append(self._declaration())
        elif word in ("modifier_call", "base_constructor_call"):
            function.modifier_statements.append(self._modifier_statement(word, token.line))
        elif word == "ssa_params":
            self._ssa_signature(function)
        elif word == "entry":
            function.entry = self._expect_int()
        else:
            raise self._error("expected a function body line", token)
        self._end_of_line()

    def parse_function(self) -> FunctionSyntax:
        keyword = self._advance()
        name = self._name()
        parameters = self._declarations()
        returns = self._declarations() if self._accept("returns") else []
        function = FunctionSyntax(keyword.text, name, parameters, returns, keyword.line)
        while not self._at("{"):
            word = self._expect_kind(TokenKind.IDENT, "a function attribute or '{'").text
            self._function_attribute(function, word)
        self._expect("{")
        self._end_of_line()
        while not self._at("}"):
            self._function_body_line(function)
        self._expect("}")
        self._end_of_line()
        return function

    # endregion
    ###############################################################################
    # region Declarations and contracts
    ###############################################################################

    def _struct(self, line: int) -> StructSyntax:
        name = self._name()
        self._expect("{")
        fields = self._comma_list("}", self._declaration)
        return StructSyntax(name, fields, line)

    def _enum(self, line: int) -> EnumSyntax:
        name = self._name()
        self._expect("{")
        values = self._comma_list("}", self._name)
        return EnumSyntax(name, values, line)

    def _alias(self, line: int) -> AliasSyntax:
        name = self._name()
        self._expect("is")
        return AliasSyntax(name, self.parse_type(), line)

    def _common_declaration(self, declarations: Declarations) -> bool:
        """Parse a type, struct, enum, event, error, function or modifier, if one starts here."""
        token = self._current
        word = token.text if token.kind is TokenKind.IDENT else ""
        if word in ("function", "modifier"):
            declarations.functions.append(self.parse_function())
            return True
        if word not in ("type", "struct", "enum", "event", "error"):
            return False
        self._advance()
        if word == "type":
            declarations.aliases.append(self._alias(token.line))
        elif word == "struct":
            declarations.structs.append(self._struct(token.line))
        elif word == "enum":
            declarations.enums.append(self._enum(token.line))
        elif word == "event":
            event = EventSyntax(self._name(), self._declarations(), token.line)
            event.anonymous = self._accept("anonymous")
            declarations.events.append(event)
        else:
            declarations.errors.append(ErrorSyntax(self._name(), self._declarations(), token.line))
        self._end_of_line()
        return True

    def _state_variable(self, line: int) -> StateVariableSyntax:
        name = self._name()
        self._expect(":")
        var_type = self.parse_type()
        visibility = self._expect_word(VISIBILITIES, "a visibility")
        flags: set[str] = set()
        location: str | None = None
        while self._current.kind is TokenKind.IDENT:
            word = self._advance().text
            if word in ("constant", "immutable"):
                flags.add(word)
            elif word in LOCATIONS:
                location = word
            else:
                raise self._error(f"unknown state variable attribute {word!r}")
        self._end_of_line()
        return StateVariableSyntax(name, var_type, visibility, flags, location, line)

    def _name_list(self) -> list[str]:
        names = [self._expect_kind(TokenKind.IDENT, "a contract name").text]
        while self._accept(","):
            names.append(self._expect_kind(TokenKind.IDENT, "a contract name").text)
        return names

    def _contract_header(self) -> ContractSyntax:
        start = self._current
        abstract = self._accept("abstract")
        kind = self._expect_word(CONTRACT_KINDS, "a contract kind")
        contract = ContractSyntax(self._name(), kind, start.line, abstract=abstract)
        if self._accept("named"):
            contract.real_name = self._expect_kind(TokenKind.STRING, "the contract's name").text
        if self._accept("is"):
            contract.bases = self._name_list()
        if self._accept("linearized"):
            contract.linearized = self._name_list()
        if self._accept("calls"):
            self._expect("(")
            contract.base_constructors_called = self._name_list()
            self._expect(")")
        self._expect("{")
        self._end_of_line()
        return contract

    def parse_contract(self) -> ContractSyntax:
        contract = self._contract_header()
        while not self._at("}"):
            if self._common_declaration(contract.declarations):
                continue
            token = self._advance()
            if token.text == "state":
                contract.state_variables.append(self._state_variable(token.line))
            elif token.text == "layout":
                contract.storage_layout = self._expect_int()
                self._end_of_line()
            else:
                raise self._error("expected a contract member", token)
        self._expect("}")
        self._end_of_line()
        return contract

    def _header(self) -> FileSyntax:
        self._skip_newlines()
        self._expect("slithir")
        version = self._expect_int()
        ssa = self._accept("ssa")
        self._end_of_line()
        self._expect("compiler")
        language = self._expect_kind(TokenKind.IDENT, "a language").text
        compiler_version = self._expect_kind(TokenKind.STRING, "a compiler version").text
        self._end_of_line()
        return FileSyntax(version, language, compiler_version, ssa=ssa)

    def parse_file(self) -> FileSyntax:
        result = self._header()
        while self._current.kind is not TokenKind.EOF:
            if self._common_declaration(result.declarations):
                continue
            if self._accept("const"):
                result.constants.append(self._declaration_with_name())
                self._end_of_line()
                continue
            result.contracts.append(self.parse_contract())
        return result

    def _declaration_with_name(self) -> VariableDeclaration:
        line = self._current.line
        name = self._name()
        self._expect(":")
        return VariableDeclaration(name, self.parse_type(), None, line)


def parse_text(text: str) -> FileSyntax:
    return Parser(text).parse_file()
