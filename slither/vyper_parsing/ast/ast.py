"""
Conversion of the JSON annotated AST emitted by ``vyper -f annotated_ast`` into typed nodes.
"""

from collections.abc import Callable

from slither.vyper_parsing.ast.types import (
    AnnAssign,
    Arg,
    Arguments,
    Assert,
    Assign,
    ASTNode,
    Attribute,
    AugAssign,
    BinOp,
    BoolOp,
    Break,
    Bytes,
    Call,
    Compare,
    Continue,
    Decimal,
    DeclRef,
    EllipsisNode,
    ErrorDef,
    EventDef,
    Expr,
    ExtCall,
    FlagDef,
    For,
    FunctionDef,
    Hex,
    If,
    IfExp,
    ImportDecl,
    Int,
    InterfaceDef,
    JsonDict,
    Keyword,
    Log,
    Module,
    ModuleDirective,
    Name,
    NameConstant,
    NamedExpr,
    Pass,
    Raise,
    Return,
    Str,
    StructDef,
    Subscript,
    Tuple,
    UnaryOp,
    VariableDecl,
    VyList,
    vy_type_from_json,
)


class ParsingError(Exception):
    pass


BINOP_SYMBOLS: dict[str, str] = {
    "Add": "+",
    "Sub": "-",
    "Mult": "*",
    # `/` only applies to decimals, `//` is the integer division. Both truncate toward zero,
    # which is the semantics of SlithIR's division.
    "Div": "/",
    "FloorDiv": "/",
    "Mod": "%",
    "Pow": "**",
    "BitAnd": "&",
    "BitOr": "|",
    "BitXor": "^",
    "LShift": "<<",
    "RShift": ">>",
}

COMPARE_SYMBOLS: dict[str, str] = {
    "Eq": "==",
    "NotEq": "!=",
    "Lt": "<",
    "LtE": "<=",
    "Gt": ">",
    "GtE": ">=",
    "In": "in",
    "NotIn": "not in",
}

BOOLOP_SYMBOLS: dict[str, str] = {"And": "&&", "Or": "||"}

UNARY_SYMBOLS: dict[str, str] = {"Not": "!", "USub": "-", "Invert": "~"}

DIRECTIVES: dict[str, str] = {
    "ImplementsDecl": "implements",
    "InitializesDecl": "initializes",
    "UsesDecl": "uses",
    "ExportsDecl": "exports",
}


def _base(raw: JsonDict) -> JsonDict:
    raw_type = raw.get("type")
    return {
        "src": str(raw["src"]),
        "node_id": int(raw["node_id"]),
        "vy_type": vy_type_from_json(raw_type) if isinstance(raw_type, dict) else None,
    }


def _op(raw: JsonDict, table: dict[str, str]) -> str:
    name = str(raw["op"]["ast_type"])
    if name not in table:
        raise ParsingError(f"Unsupported Vyper operator {name} at {raw['src']}")
    return table[name]


def _doc_string(raw: JsonDict) -> str | None:
    doc = raw.get("doc_string")
    if isinstance(doc, dict):
        return str(doc["value"])
    return None


def _body(raw: JsonDict, key: str = "body") -> list[ASTNode]:
    return [parse(x) for x in raw[key]]


def _optional(raw: JsonDict, key: str) -> ASTNode | None:
    value = raw.get(key)
    return parse(value) if isinstance(value, dict) else None


def _name(raw: JsonDict) -> Name:
    node = parse(raw)
    if not isinstance(node, Name):
        raise ParsingError(f"Expected a name at {raw['src']}, found {raw['ast_type']}")
    return node


def parse_module(raw: JsonDict) -> Module:
    body: list[ASTNode] = []
    for node in raw["body"]:
        if node["ast_type"] in ("Import", "ImportFrom"):
            body.extend(parse_imports(node))
        else:
            body.append(parse(node))
    path = str(raw.get("path", raw["name"]))
    settings = raw.get("settings")
    nonreentrancy = isinstance(settings, dict) and settings.get("nonreentrancy_by_default") is True
    return Module(
        name=str(raw["name"]),
        path=path,
        resolved_path=str(raw.get("resolved_path", path)),
        source_id=int(raw.get("source_id", 0)),
        is_interface=bool(raw.get("is_interface", path.endswith(".vyi"))),
        nonreentrancy_by_default=nonreentrancy,
        doc_string=_doc_string(raw),
        body=body,
        **_base(raw),
    )


def parse_imports(raw: JsonDict) -> list[ImportDecl]:
    """Parse an import statement; Vyper 0.5 allows several names per statement."""
    infos: list[JsonDict] = []
    if isinstance(raw.get("import_infos"), list):
        infos = list(raw["import_infos"])
    elif isinstance(raw.get("import_info"), dict):
        infos = [raw["import_info"]]
    if not infos:
        raise ParsingError(f"Unresolved import at {raw['src']}")
    imports: list[ImportDecl] = []
    for info in infos:
        source_id = info.get("source_id")
        imports.append(
            ImportDecl(
                alias=str(info["alias"]),
                qualified_name=str(info["qualified_module_name"]),
                import_source_id=int(source_id) if isinstance(source_id, int) else None,
                resolved_path=str(info["resolved_path"]) if "resolved_path" in info else None,
                **_base(raw),
            )
        )
    return imports


def parse_directive(raw: JsonDict) -> ModuleDirective:
    annotation = raw.get("annotation")
    if not isinstance(annotation, dict):
        # Vyper 0.5 lists the implemented interfaces as children
        children = raw.get("children") or []
        annotation = children[0] if len(children) == 1 else {**raw, "ast_type": "Tuple"}
        if len(children) != 1:
            annotation["elements"] = children
    return ModuleDirective(
        kind=DIRECTIVES[str(raw["ast_type"])], annotation=parse(annotation), **_base(raw)
    )


def parse_event_def(raw: JsonDict) -> EventDef:
    return EventDef(
        name=str(raw["name"]), doc_string=_doc_string(raw), body=_body(raw), **_base(raw)
    )


def parse_error_def(raw: JsonDict) -> ErrorDef:
    return ErrorDef(
        name=str(raw["name"]), doc_string=_doc_string(raw), body=_body(raw), **_base(raw)
    )


def parse_struct_def(raw: JsonDict) -> StructDef:
    return StructDef(
        name=str(raw["name"]), doc_string=_doc_string(raw), body=_body(raw), **_base(raw)
    )


def parse_flag_def(raw: JsonDict) -> FlagDef:
    members = [str(item["value"]["id"]) for item in raw["body"] if item["ast_type"] == "Expr"]
    return FlagDef(
        name=str(raw["name"]), doc_string=_doc_string(raw), members=members, **_base(raw)
    )


def parse_interface_def(raw: JsonDict) -> InterfaceDef:
    return InterfaceDef(
        name=str(raw["name"]), doc_string=_doc_string(raw), body=_body(raw), **_base(raw)
    )


def parse_variable_decl(raw: JsonDict) -> VariableDecl:
    return VariableDecl(
        target=_name(raw["target"]),
        annotation=parse(raw["annotation"]),
        value=_optional(raw, "value"),
        is_constant=bool(raw["is_constant"]),
        is_immutable=bool(raw["is_immutable"]),
        is_public=bool(raw["is_public"]),
        is_transient=bool(raw.get("is_transient", False)),
        is_reentrant=bool(raw.get("is_reentrant", False)),
        **_base(raw),
    )


def parse_arg(raw: JsonDict) -> Arg:
    return Arg(arg=str(raw["arg"]), annotation=parse(raw["annotation"]), **_base(raw))


def parse_arguments(raw: JsonDict) -> Arguments:
    return Arguments(
        args=[parse_arg(x) for x in raw["args"]], defaults=_body(raw, "defaults"), **_base(raw)
    )


def parse_function_def(raw: JsonDict) -> FunctionDef:
    return FunctionDef(
        name=str(raw["name"]),
        doc_string=_doc_string(raw),
        args=parse_arguments(raw["args"]),
        returns=_optional(raw, "returns"),
        decorators=_body(raw, "decorator_list"),
        body=_body(raw),
        **_base(raw),
    )


def parse_ann_assign(raw: JsonDict) -> AnnAssign:
    return AnnAssign(
        target=_name(raw["target"]),
        annotation=parse(raw["annotation"]),
        value=_optional(raw, "value"),
        **_base(raw),
    )


def parse_assign(raw: JsonDict) -> Assign:
    return Assign(target=parse(raw["target"]), value=parse(raw["value"]), **_base(raw))


def parse_aug_assign(raw: JsonDict) -> AugAssign:
    return AugAssign(
        target=parse(raw["target"]),
        op=_op(raw, BINOP_SYMBOLS),
        value=parse(raw["value"]),
        **_base(raw),
    )


def parse_expr(raw: JsonDict) -> Expr:
    return Expr(value=parse(raw["value"]), **_base(raw))


def parse_log(raw: JsonDict) -> Log:
    return Log(value=parse(raw["value"]), **_base(raw))


def parse_return(raw: JsonDict) -> Return:
    return Return(value=_optional(raw, "value"), **_base(raw))


def parse_if(raw: JsonDict) -> If:
    return If(test=parse(raw["test"]), body=_body(raw), orelse=_body(raw, "orelse"), **_base(raw))


def parse_for(raw: JsonDict) -> For:
    target = parse(raw["target"])
    if not isinstance(target, AnnAssign):
        raise ParsingError(f"Untyped loop variable at {raw['src']}: Vyper >= 0.4 is required")
    return For(target=target, iter=parse(raw["iter"]), body=_body(raw), **_base(raw))


def parse_break(raw: JsonDict) -> Break:
    return Break(**_base(raw))


def parse_continue(raw: JsonDict) -> Continue:
    return Continue(**_base(raw))


def parse_pass(raw: JsonDict) -> Pass:
    return Pass(**_base(raw))


def parse_assert(raw: JsonDict) -> Assert:
    return Assert(test=parse(raw["test"]), msg=_optional(raw, "msg"), **_base(raw))


def parse_raise(raw: JsonDict) -> Raise:
    return Raise(exc=_optional(raw, "exc"), **_base(raw))


def _variable_decl(raw: JsonDict, name: str) -> DeclRef | None:
    """Declaration of the variable that the node reads or writes directly."""
    for key in ("variable_reads", "variable_writes"):
        for access in raw.get(key) or []:
            if access.get("name") == name and not access.get("access_path"):
                decl = access["decl_node"]
                return DeclRef(source_id=int(decl["source_id"]), node_id=int(decl["node_id"]))
    return None


def parse_name(raw: JsonDict) -> Name:
    name = str(raw["id"])
    return Name(id=name, decl=_variable_decl(raw, name), **_base(raw))


def parse_attribute(raw: JsonDict) -> Attribute:
    attr = str(raw["attr"])
    return Attribute(
        value=parse(raw["value"]), attr=attr, decl=_variable_decl(raw, attr), **_base(raw)
    )


def parse_keyword(raw: JsonDict) -> Keyword:
    return Keyword(arg=str(raw["arg"]), value=parse(raw["value"]), **_base(raw))


def parse_call(raw: JsonDict) -> Call:
    return Call(
        func=parse(raw["func"]),
        args=_body(raw, "args"),
        keywords=[parse_keyword(x) for x in raw["keywords"]],
        **_base(raw),
    )


def _parse_ext_call(raw: JsonDict, is_static: bool) -> ExtCall:
    call = parse(raw["value"])
    if not isinstance(call, Call):
        raise ParsingError(f"Expected a call after extcall/staticcall at {raw['src']}")
    return ExtCall(call=call, is_static=is_static, **_base(raw))


def parse_ext_call(raw: JsonDict) -> ExtCall:
    return _parse_ext_call(raw, is_static=False)


def parse_static_call(raw: JsonDict) -> ExtCall:
    return _parse_ext_call(raw, is_static=True)


def parse_subscript(raw: JsonDict) -> Subscript:
    return Subscript(value=parse(raw["value"]), slice=parse(raw["slice"]), **_base(raw))


def parse_tuple(raw: JsonDict) -> Tuple:
    return Tuple(elements=_body(raw, "elements"), **_base(raw))


def parse_list(raw: JsonDict) -> VyList:
    return VyList(elements=_body(raw, "elements"), **_base(raw))


def parse_bin_op(raw: JsonDict) -> BinOp:
    return BinOp(
        left=parse(raw["left"]),
        op=_op(raw, BINOP_SYMBOLS),
        right=parse(raw["right"]),
        **_base(raw),
    )


def parse_compare(raw: JsonDict) -> Compare:
    return Compare(
        left=parse(raw["left"]),
        op=_op(raw, COMPARE_SYMBOLS),
        right=parse(raw["right"]),
        **_base(raw),
    )


def parse_bool_op(raw: JsonDict) -> BoolOp:
    return BoolOp(op=_op(raw, BOOLOP_SYMBOLS), values=_body(raw, "values"), **_base(raw))


def parse_unary_op(raw: JsonDict) -> UnaryOp:
    return UnaryOp(op=_op(raw, UNARY_SYMBOLS), operand=parse(raw["operand"]), **_base(raw))


def parse_if_exp(raw: JsonDict) -> IfExp:
    return IfExp(
        test=parse(raw["test"]),
        body=parse(raw["body"]),
        orelse=parse(raw["orelse"]),
        **_base(raw),
    )


def parse_int(raw: JsonDict) -> Int:
    return Int(value=int(raw["value"]), **_base(raw))


def parse_decimal(raw: JsonDict) -> Decimal:
    return Decimal(value=str(raw["value"]), **_base(raw))


def parse_hex(raw: JsonDict) -> Hex:
    return Hex(value=str(raw["value"]), **_base(raw))


def parse_str(raw: JsonDict) -> Str:
    return Str(value=str(raw["value"]), **_base(raw))


def parse_bytes(raw: JsonDict) -> Bytes:
    return Bytes(value=str(raw["value"]), **_base(raw))


def parse_name_constant(raw: JsonDict) -> NameConstant:
    return NameConstant(value=bool(raw["value"]), **_base(raw))


def parse_named_expr(raw: JsonDict) -> NamedExpr:
    return NamedExpr(target=parse(raw["target"]), value=parse(raw["value"]), **_base(raw))


def parse_ellipsis(raw: JsonDict) -> EllipsisNode:
    return EllipsisNode(**_base(raw))


def parse(raw: JsonDict) -> ASTNode:
    ast_type = str(raw["ast_type"])
    parser = PARSERS.get(ast_type)
    if parser is None:
        raise ParsingError(f"Unsupported Vyper node {ast_type} at {raw.get('src')}")
    return parser(raw)


PARSERS: dict[str, Callable[[JsonDict], ASTNode]] = {
    "Module": parse_module,
    "ImplementsDecl": parse_directive,
    "InitializesDecl": parse_directive,
    "UsesDecl": parse_directive,
    "ExportsDecl": parse_directive,
    "EventDef": parse_event_def,
    "ErrorDef": parse_error_def,
    "StructDef": parse_struct_def,
    "FlagDef": parse_flag_def,
    "InterfaceDef": parse_interface_def,
    "VariableDecl": parse_variable_decl,
    "FunctionDef": parse_function_def,
    "arguments": parse_arguments,
    "arg": parse_arg,
    "AnnAssign": parse_ann_assign,
    "Assign": parse_assign,
    "AugAssign": parse_aug_assign,
    "Expr": parse_expr,
    "Log": parse_log,
    "Return": parse_return,
    "If": parse_if,
    "For": parse_for,
    "Break": parse_break,
    "Continue": parse_continue,
    "Pass": parse_pass,
    "Assert": parse_assert,
    "Raise": parse_raise,
    "Name": parse_name,
    "Attribute": parse_attribute,
    "keyword": parse_keyword,
    "Call": parse_call,
    "ExtCall": parse_ext_call,
    "StaticCall": parse_static_call,
    "Subscript": parse_subscript,
    "Tuple": parse_tuple,
    "List": parse_list,
    "BinOp": parse_bin_op,
    "Compare": parse_compare,
    "BoolOp": parse_bool_op,
    "UnaryOp": parse_unary_op,
    "IfExp": parse_if_exp,
    "Int": parse_int,
    "Decimal": parse_decimal,
    "Hex": parse_hex,
    "Str": parse_str,
    "Bytes": parse_bytes,
    "HexBytes": parse_bytes,
    "NameConstant": parse_name_constant,
    "Ellipsis": parse_ellipsis,
    "NamedExpr": parse_named_expr,
}
