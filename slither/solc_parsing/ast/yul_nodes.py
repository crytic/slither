"""
Typed Yul AST, the inline assembly of slither.solc_parsing.ast.nodes.InlineAssembly.

solc >= 0.6 gives inline assembly as a Yul AST in its compact JSON, converted by
slither.solc_parsing.ast.compact; for older solc, slither.solc_parsing.yul.text parses the
assembly's source text into the same nodes. Field names follow solc's Yul AST, in snake_case.

`src` is the node's location, "start:length:file" in bytes, as in solc's AST: the identifiers
of inline assembly bind to Solidity declarations by it (InlineAssembly.external_references).
"""

from __future__ import annotations

from dataclasses import dataclass, fields


@dataclass(slots=True, kw_only=True)
class YulNode:
    src: str


# region Expressions


@dataclass(slots=True, kw_only=True)
class YulIdentifier(YulNode):
    name: str


@dataclass(slots=True, kw_only=True)
class YulLiteral(YulNode):
    # "number", "string" or "bool"; "" in solc versions that omit it
    kind: str
    # The literal as written, a string's content; None for a string given only in hex
    value: str | None
    # A string literal's bytes in hex (solc >= 0.8.16 gives only these for some strings)
    hex_value: str | None = None


@dataclass(slots=True, kw_only=True)
class YulFunctionCall(YulNode):
    function_name: YulIdentifier
    arguments: list[YulExpression]


type YulExpression = YulIdentifier | YulLiteral | YulFunctionCall


# endregion
# region Statements


@dataclass(slots=True, kw_only=True)
class YulTypedName(YulNode):
    name: str


@dataclass(slots=True, kw_only=True)
class YulBlock(YulNode):
    statements: list[YulStatement]


@dataclass(slots=True, kw_only=True)
class YulVariableDeclaration(YulNode):
    variables: list[YulTypedName]
    # None for a declaration without value, as in "let x"
    value: YulExpression | None = None


@dataclass(slots=True, kw_only=True)
class YulAssignment(YulNode):
    variable_names: list[YulIdentifier]
    value: YulExpression


@dataclass(slots=True, kw_only=True)
class YulExpressionStatement(YulNode):
    expression: YulExpression


@dataclass(slots=True, kw_only=True)
class YulIf(YulNode):
    condition: YulExpression
    body: YulBlock


@dataclass(slots=True, kw_only=True)
class YulCase(YulNode):
    # None for the default case
    value: YulLiteral | None
    body: YulBlock


@dataclass(slots=True, kw_only=True)
class YulSwitch(YulNode):
    expression: YulExpression
    cases: list[YulCase]


@dataclass(slots=True, kw_only=True)
class YulForLoop(YulNode):
    pre: YulBlock
    condition: YulExpression
    post: YulBlock
    body: YulBlock


@dataclass(slots=True, kw_only=True)
class YulFunctionDefinition(YulNode):
    name: str
    parameters: list[YulTypedName]
    return_variables: list[YulTypedName]
    body: YulBlock


@dataclass(slots=True, kw_only=True)
class YulBreak(YulNode):
    pass


@dataclass(slots=True, kw_only=True)
class YulContinue(YulNode):
    pass


@dataclass(slots=True, kw_only=True)
class YulLeave(YulNode):
    pass


type YulStatement = (
    YulBlock
    | YulVariableDeclaration
    | YulAssignment
    | YulExpressionStatement
    | YulIf
    | YulSwitch
    | YulForLoop
    | YulFunctionDefinition
    | YulBreak
    | YulContinue
    | YulLeave
)

# endregion


_JSON_KEYS = {
    "function_name": "functionName",
    "variable_names": "variableNames",
    "return_variables": "returnVariables",
    "hex_value": "hexValue",
}


def as_json(node: object) -> object:
    """node as solc's compact JSON, for slither.solc_parsing.yul.parse_yul, which reads the
    JSON until it reads these nodes."""
    if isinstance(node, list):
        return [as_json(item) for item in node]
    if not isinstance(node, YulNode):
        return node
    raw: dict[str, object] = {"nodeType": type(node).__name__}
    for field in fields(node):
        raw[_JSON_KEYS.get(field.name, field.name)] = as_json(getattr(node, field.name))
    if isinstance(node, YulCase) and node.value is None:
        raw["value"] = "default"
    if isinstance(node, YulVariableDeclaration) and node.value is None:
        del raw["value"]
    return raw
