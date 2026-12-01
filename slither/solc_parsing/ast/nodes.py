"""
Typed Solidity AST.

solc emits its AST in two JSON flavors: the compact format ("nodeType" keys, solc >= 0.4.12) and
the legacy format ("name"/"attributes"/"children" keys, solc < 0.8). Both are converted into the
dataclasses below (see slither.solc_parsing.ast.compact and slither.solc_parsing.ast.legacy), so
the rest of slither.solc_parsing never reads raw JSON and does not need to know which flavor it is
working on.

Field names follow solc's compact AST, in snake_case. Differences between solc versions (renamed
attributes, attributes added later) are resolved during the conversion: a field is None only when
the information is absent from the source AST.

Inline assembly holds its Yul AST (InlineAssembly.yul), typed in slither.solc_parsing.ast.yul_nodes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from slither.solc_parsing.ast.yul_nodes import YulBlock

# A JSON object as produced by json.loads
type JsonDict = dict[str, object]


@dataclass(slots=True, kw_only=True)
class ASTNode:
    src: str
    # None for nodes synthesized by slither
    id: int | None = None


# region Expressions


@dataclass(slots=True, kw_only=True)
class ExpressionNode(ASTNode):
    type_string: str | None = None


@dataclass(slots=True, kw_only=True)
class Assignment(ExpressionNode):
    operator: str
    left_hand_side: Expression
    right_hand_side: Expression


@dataclass(slots=True, kw_only=True)
class BinaryOperation(ExpressionNode):
    operator: str
    left_expression: Expression
    right_expression: Expression
    # Type both operands are converted to, as printed by solc (solc >= 0.4.12)
    common_type: str | None = None
    # Id of the function implementing a user defined operator
    function: int | None = None


@dataclass(slots=True, kw_only=True)
class UnaryOperation(ExpressionNode):
    operator: str
    prefix: bool
    sub_expression: Expression
    # Id of the function implementing a user defined operator
    function: int | None = None


@dataclass(slots=True, kw_only=True)
class Conditional(ExpressionNode):
    condition: Expression
    true_expression: Expression
    false_expression: Expression


@dataclass(slots=True, kw_only=True)
class TupleExpression(ExpressionNode):
    # None for an omitted component, as in "(a, , c) = f()"
    components: list[Expression | None]
    is_inline_array: bool = False


@dataclass(slots=True, kw_only=True)
class FunctionCall(ExpressionNode):
    # "functionCall", "typeConversion" or "structConstructorCall"
    kind: str
    expression: Expression
    arguments: list[Expression]
    # Argument names of a call with named arguments, as in "f({a: 1})"; empty otherwise
    names: list[str]

    @property
    def is_type_conversion(self) -> bool:
        return self.kind == "typeConversion"


@dataclass(slots=True, kw_only=True)
class FunctionCallOptions(ExpressionNode):
    expression: Expression
    names: list[str]
    options: list[Expression]


@dataclass(slots=True, kw_only=True)
class NewExpression(ExpressionNode):
    type_name: TypeName


@dataclass(slots=True, kw_only=True)
class MemberAccess(ExpressionNode):
    expression: Expression
    member_name: str
    # Set when the member is a declaration, as in "L.f", "C.S" or "Alias.X"
    referenced_declaration: int | None = None


@dataclass(slots=True, kw_only=True)
class IndexAccess(ExpressionNode):
    base_expression: Expression
    # None when the access denotes a type, as in "abi.decode(data, (uint[]))"
    index_expression: Expression | None


@dataclass(slots=True, kw_only=True)
class IndexRangeAccess(ExpressionNode):
    base_expression: Expression
    start_expression: Expression | None
    end_expression: Expression | None


@dataclass(slots=True, kw_only=True)
class Identifier(ExpressionNode):
    name: str
    referenced_declaration: int | None = None


@dataclass(slots=True, kw_only=True)
class ElementaryTypeNameExpression(ExpressionNode):
    type_name: ElementaryTypeName


@dataclass(slots=True, kw_only=True)
class Literal(ExpressionNode):
    # "number", "string", "bool", "hexString" or "unicodeString"; None if solc did not report it
    kind: str | None
    # None for hex literals, which only have a hex_value
    value: str | None
    hex_value: str | None
    subdenomination: str | None = None


# endregion
# region Type names


@dataclass(slots=True, kw_only=True)
class IdentifierPath(ASTNode):
    # Possibly qualified name, as in "L.f" or "I.S"
    name: str
    referenced_declaration: int | None = None


@dataclass(slots=True, kw_only=True)
class ElementaryTypeName(ASTNode):
    name: str
    # "payable" for "address payable"
    state_mutability: str | None = None


@dataclass(slots=True, kw_only=True)
class UserDefinedTypeName(ASTNode):
    name: str | None
    # Type as printed by solc, as in "struct C.S storage pointer" or "contract I"
    type_string: str
    referenced_declaration: int | None = None


@dataclass(slots=True, kw_only=True)
class FunctionTypeName(ASTNode):
    parameter_types: ParameterList
    return_parameter_types: ParameterList
    visibility: str | None = None
    state_mutability: str | None = None


@dataclass(slots=True, kw_only=True)
class Mapping(ASTNode):
    key_type: TypeName
    value_type: TypeName


@dataclass(slots=True, kw_only=True)
class ArrayTypeName(ASTNode):
    base_type: TypeName
    length: Expression | None


# endregion
# region Statements


@dataclass(slots=True, kw_only=True)
class Block(ASTNode):
    statements: list[Statement]


@dataclass(slots=True, kw_only=True)
class UncheckedBlock(ASTNode):
    statements: list[Statement]


@dataclass(slots=True, kw_only=True)
class PlaceholderStatement(ASTNode):
    pass


@dataclass(slots=True, kw_only=True)
class IfStatement(ASTNode):
    condition: Expression
    true_body: Statement
    false_body: Statement | None


@dataclass(slots=True, kw_only=True)
class WhileStatement(ASTNode):
    condition: Expression
    body: Statement


@dataclass(slots=True, kw_only=True)
class DoWhileStatement(ASTNode):
    condition: Expression
    body: Statement


@dataclass(slots=True, kw_only=True)
class ForStatement(ASTNode):
    initialization_expression: Statement | None
    condition: Expression | None
    loop_expression: Statement | None
    body: Statement


@dataclass(slots=True, kw_only=True)
class Continue(ASTNode):
    pass


@dataclass(slots=True, kw_only=True)
class Break(ASTNode):
    pass


@dataclass(slots=True, kw_only=True)
class Return(ASTNode):
    expression: Expression | None


@dataclass(slots=True, kw_only=True)
class Throw(ASTNode):
    pass


@dataclass(slots=True, kw_only=True)
class EmitStatement(ASTNode):
    event_call: Expression


@dataclass(slots=True, kw_only=True)
class RevertStatement(ASTNode):
    error_call: Expression


@dataclass(slots=True, kw_only=True)
class VariableDeclarationStatement(ASTNode):
    # None for an omitted variable, as in "(, uint b) = f()"
    declarations: list[VariableDeclaration | None]
    initial_value: Expression | None


@dataclass(slots=True, kw_only=True)
class ExpressionStatement(ASTNode):
    expression: Expression


@dataclass(slots=True, kw_only=True)
class TryCatchClause(ASTNode):
    # "" for the success clause and for "catch", otherwise "Error" or "Panic"
    error_name: str
    parameters: ParameterList | None
    block: Block


@dataclass(slots=True, kw_only=True)
class TryStatement(ASTNode):
    external_call: Expression
    # The first clause is the success clause
    clauses: list[TryCatchClause]


@dataclass(slots=True, kw_only=True)
class ExternalReference:
    """A Solidity declaration an assembly identifier refers to, as in "x" or "x.slot"."""

    declaration: int
    # "slot", "offset", "length", "address" or "selector"; None for the value itself
    suffix: str | None = None


@dataclass(slots=True, kw_only=True)
class InlineAssembly(ASTNode):
    # Yul AST (solc >= 0.6.0)
    yul: YulBlock | None
    # Assembly source text (solc < 0.6.0)
    operations: str | None
    # The Solidity declarations the Yul identifiers refer to, by location of the identifier
    external_references: dict[str, ExternalReference] = field(default_factory=dict)


# endregion
# region Declarations


@dataclass(slots=True, kw_only=True)
class VariableDeclaration(ASTNode):
    name: str
    # None for "var" declarations, whose type is only known through type_string
    type_name: TypeName | None
    value: Expression | None
    type_string: str | None
    # "mutable", "constant" or "immutable"
    mutability: str
    visibility: str
    # "default", "storage", "memory", "calldata" or "transient"; None if solc did not report it
    storage_location: str | None
    indexed: bool | None = None
    documentation: str | None = None


@dataclass(slots=True, kw_only=True)
class ParameterList(ASTNode):
    parameters: list[VariableDeclaration]


@dataclass(slots=True, kw_only=True)
class ModifierInvocation(ASTNode):
    modifier_name: Identifier | IdentifierPath
    # None when the modifier is used without parentheses
    arguments: list[Expression] | None
    # A base constructor call slither builds from the arguments of an inheritance specifier
    in_inheritance_list: bool = False


@dataclass(slots=True, kw_only=True)
class FunctionDefinition(ASTNode):
    name: str
    # "function", "constructor", "fallback", "receive" or "freeFunction"
    kind: str
    # "pure", "view", "nonpayable" or "payable"
    state_mutability: str
    visibility: str
    virtual: bool
    parameters: ParameterList
    return_parameters: ParameterList
    modifiers: list[ModifierInvocation]
    body: Block | None
    # Ids of the functions this function overrides
    base_functions: list[int]
    # Contracts listed in "override(A, B)"
    overrides: list[UserDefinedTypeName | IdentifierPath]
    documentation: str | None = None
    # The constructor slither synthesizes for a contract without one that gives arguments to
    # its base constructors in its inheritance list
    implicit: bool = False


@dataclass(slots=True, kw_only=True)
class ModifierDefinition(ASTNode):
    name: str
    visibility: str
    virtual: bool
    parameters: ParameterList
    body: Block | None
    overrides: list[UserDefinedTypeName | IdentifierPath]
    documentation: str | None = None


@dataclass(slots=True, kw_only=True)
class EventDefinition(ASTNode):
    name: str
    parameters: ParameterList
    # An anonymous event logs no topic for its signature
    anonymous: bool = False
    documentation: str | None = None


@dataclass(slots=True, kw_only=True)
class ErrorDefinition(ASTNode):
    name: str
    parameters: ParameterList
    documentation: str | None = None


@dataclass(slots=True, kw_only=True)
class StructDefinition(ASTNode):
    name: str
    canonical_name: str | None
    members: list[VariableDeclaration]


@dataclass(slots=True, kw_only=True)
class EnumValue(ASTNode):
    name: str


@dataclass(slots=True, kw_only=True)
class EnumDefinition(ASTNode):
    name: str
    canonical_name: str | None
    members: list[EnumValue]


@dataclass(slots=True, kw_only=True)
class UserDefinedValueTypeDefinition(ASTNode):
    name: str
    underlying_type: ElementaryTypeName


@dataclass(slots=True, kw_only=True)
class UsingForFunction:
    """One entry of "using {f, g as +} for T"."""

    # Set for a function entry
    function: IdentifierPath | None
    # Set, together with operator, for a user defined operator entry
    definition: IdentifierPath | None = None
    operator: str | None = None


@dataclass(slots=True, kw_only=True)
class UsingForDirective(ASTNode):
    # Set for "using L for T", None for "using {f} for T"
    library_name: UserDefinedTypeName | IdentifierPath | None
    function_list: list[UsingForFunction]
    # None for "using L for *"
    type_name: TypeName | None
    is_global: bool = False


@dataclass(slots=True, kw_only=True)
class InheritanceSpecifier(ASTNode):
    base_name: UserDefinedTypeName | IdentifierPath
    # None if the base constructor is not called here; [] for "is A()"
    arguments: list[Expression] | None


@dataclass(slots=True, kw_only=True)
class ContractDefinition(ASTNode):
    name: str
    # "contract", "interface" or "library"; None for solc versions that did not report it
    contract_kind: str | None
    abstract: bool
    fully_implemented: bool
    linearized_base_contracts: list[int]
    base_contracts: list[InheritanceSpecifier]
    nodes: list[ContractPart]
    # Base slot of "layout at <expr>" (solc >= 0.8.29)
    storage_layout_base_slot: Expression | None = None
    documentation: str | None = None


@dataclass(slots=True, kw_only=True)
class PragmaDirective(ASTNode):
    literals: list[str]


@dataclass(slots=True, kw_only=True)
class SymbolAlias:
    """One entry of 'import {foreign as local} from "..."'."""

    # None when solc did not resolve the imported symbol (solc 0.5.12)
    foreign: str | None
    local: str | None


@dataclass(slots=True, kw_only=True)
class ImportDirective(ASTNode):
    absolute_path: str
    unit_alias: str | None
    symbol_aliases: list[SymbolAlias]


@dataclass(slots=True, kw_only=True)
class SourceUnit:
    # Old solc versions (legacy AST) do not report the source unit's location and id
    src: str | None
    id: int | None
    absolute_path: str | None
    # Name of each top level definition visible from this file, to its ids
    exported_symbols: dict[str, list[int]]
    nodes: list[SourceUnitPart]


# endregion

type Expression = (
    Assignment
    | BinaryOperation
    | UnaryOperation
    | Conditional
    | TupleExpression
    | FunctionCall
    | FunctionCallOptions
    | NewExpression
    | MemberAccess
    | IndexAccess
    | IndexRangeAccess
    | Identifier
    | ElementaryTypeNameExpression
    | Literal
)

type TypeName = (
    ElementaryTypeName | UserDefinedTypeName | FunctionTypeName | Mapping | ArrayTypeName
)

type Statement = (
    Block
    | UncheckedBlock
    | PlaceholderStatement
    | IfStatement
    | WhileStatement
    | DoWhileStatement
    | ForStatement
    | Continue
    | Break
    | Return
    | Throw
    | EmitStatement
    | RevertStatement
    | VariableDeclarationStatement
    | ExpressionStatement
    | TryStatement
    | InlineAssembly
)

type ContractPart = (
    FunctionDefinition
    | ModifierDefinition
    | EventDefinition
    | ErrorDefinition
    | VariableDeclaration
    | StructDefinition
    | EnumDefinition
    | UsingForDirective
    | UserDefinedValueTypeDefinition
)

type SourceUnitPart = (
    PragmaDirective
    | ImportDirective
    | ContractDefinition
    | FunctionDefinition
    | EventDefinition
    | ErrorDefinition
    | VariableDeclaration
    | StructDefinition
    | EnumDefinition
    | UsingForDirective
    | UserDefinedValueTypeDefinition
)
