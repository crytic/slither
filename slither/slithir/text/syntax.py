"""Syntax tree of the SlithIR textual format.

The parser produces these records; slither.slithir.text.builder resolves the names they hold
into Slither core objects. Keeping the two stages apart lets the builder see every declaration
before it resolves a reference, so a file may use a contract or function before declaring it.
"""

from dataclasses import dataclass, field

###################################################################################
# region Types
###################################################################################


@dataclass(frozen=True)
class NamedType:
    """An elementary type (uint256) or a user-defined type (C, C.S, S, C.Alias)."""

    name: str
    line: int


@dataclass(frozen=True)
class NoneType:
    pass


@dataclass(frozen=True)
class RawType:
    """A type kept as the compiler's type string."""

    text: str


@dataclass(frozen=True)
class ArrayTypeSyntax:
    base: "TypeSyntax"
    length: int | None
    # Dynamic array bounded to max_length elements (Vyper's DynArray): "T[max N]"
    max_length: int | None = None


@dataclass(frozen=True)
class MappingTypeSyntax:
    key: "TypeSyntax"
    value: "TypeSyntax"


@dataclass(frozen=True)
class FunctionTypeSyntax:
    params: tuple["TypeSyntax", ...]
    returns: tuple["TypeSyntax", ...]
    visibility: str = "internal"
    state_mutability: str = "nonpayable"


@dataclass(frozen=True)
class TupleTypeSyntax:
    items: tuple["TypeSyntax", ...]


@dataclass(frozen=True)
class TypeInformationSyntax:
    inner: "TypeSyntax"


@dataclass(frozen=True)
class FunctionAsType:
    ref: "FunctionRef"


TypeSyntax = (
    NamedType
    | NoneType
    | RawType
    | ArrayTypeSyntax
    | MappingTypeSyntax
    | FunctionTypeSyntax
    | TupleTypeSyntax
    | TypeInformationSyntax
    | FunctionAsType
)

# endregion
###################################################################################
# region References and operands
###################################################################################


@dataclass(frozen=True)
class FunctionRef:
    """[Contract[:Declarer].]scope*.name(param types); owner is None for top level functions."""

    owner: str | None
    declarer: str | None
    path: tuple[str, ...]
    params: tuple[TypeSyntax, ...]
    line: int


@dataclass(frozen=True)
class DispatchSyntax:
    """kind @Target.f(types) from @Declarer: a dispatch site (DispatchSite)"""

    kind: str
    target: FunctionRef
    declarer: str
    line: int


@dataclass(frozen=True)
class SignatureRef:
    """An event or custom error: [Contract.]name(param types)."""

    owner: str | None
    name: str
    params: tuple[TypeSyntax, ...]
    line: int


@dataclass(frozen=True)
class VariableRef:
    """%local, @Contract.state, @top_level, $TMP_n / $REF_n / $TUPLE_n, with optional SSA index."""

    sigil: str
    name: str
    index: int | None
    refers_to: tuple["Operand", ...] | None
    line: int


@dataclass(frozen=True)
class ConstantSyntax:
    value: bool | int | str
    type_name: str
    original: str | None
    subdenomination: str | None
    line: int


@dataclass(frozen=True)
class BuiltinVariable:
    """A Solidity variable such as msg.sender or this."""

    name: str
    line: int


@dataclass(frozen=True)
class DeclarationRef:
    """contract C, struct C.S, enum C.E, solfn "name", import "alias"."""

    kind: str
    name: str
    line: int


@dataclass(frozen=True)
class FunctionOperand:
    ref: FunctionRef


@dataclass(frozen=True)
class SignatureOperand:
    """event ..., error ... or revert ... (a call to a custom error)."""

    kind: str
    ref: SignatureRef


@dataclass(frozen=True)
class TypeOperand:
    type: TypeSyntax


@dataclass(frozen=True)
class ListOperand:
    items: tuple["Operand", ...]


Operand = (
    VariableRef
    | ConstantSyntax
    | BuiltinVariable
    | DeclarationRef
    | FunctionOperand
    | SignatureOperand
    | TypeOperand
    | ListOperand
)

# endregion
###################################################################################
# region Operations
###################################################################################


@dataclass
class LValueSyntax:
    variable: VariableRef
    type: TypeSyntax | None
    points_to: Operand | None


@dataclass
class OperationSyntax:
    """One operation line. Which fields are set depends on the opcode (see the grammar)."""

    opcode: str
    line: int
    lvalue: LValueSyntax | None = None
    operands: list[Operand] = field(default_factory=list)
    arguments: list[Operand] | None = None
    operator: str | None = None
    name: str | None = None
    type: TypeSyntax | None = None
    options: dict[str, Operand] = field(default_factory=dict)
    names: list[str] | None = None
    type_call: TypeSyntax | None = None
    nargs: int | None = None
    number: int | None = None
    call_id: str | None = None
    flags: set[str] = field(default_factory=set)
    # The dispatch site of a call's target (slither.core.declarations.dispatch)
    dispatch: "DispatchSyntax | None" = None
    # SSA results (Operation.ssa_results): the versions after the lvalue, and for each its
    # kind and values (the previous version, then the sources)
    result_refs: list[VariableRef] = field(default_factory=list)
    results: list[tuple[str, "ValueListSyntax"]] = field(default_factory=list)


# endregion
###################################################################################
# region Declarations
###################################################################################


@dataclass
class VariableDeclaration:
    name: str
    type: TypeSyntax
    location: str | None
    line: int
    indexed: bool = False
    from_tuple: bool = False
    tuple_index: int | None = None
    # A top level constant's name, when the text names it otherwise (name = "...")
    real_name: str | None = None
    # A top level constant's integer value
    value: int | None = None


@dataclass
class ValueListSyntax:
    """Values from other functions (callers' arguments, other functions' state versions): an
    IR variable carries its type, a reference its target, as their definitions are elsewhere."""

    line: int
    operands: list[Operand] = field(default_factory=list)
    operand_types: dict[int, TypeSyntax] = field(default_factory=dict)
    operand_points_to: dict[int, Operand] = field(default_factory=dict)


@dataclass
class NodeSyntax:
    node_id: int
    node_type: str
    line: int
    checked: bool | None = None
    yul: bool = False
    dead: bool = False
    declaration: VariableRef | None = None
    inline_asm: str | None = None
    # Try/catch clause handled by the node: kind and parameters (None: unnamed)
    clause_kind: str | None = None
    clause_parameters: list["VariableRef | None"] = field(default_factory=list)
    # SSA block parameters and their types, and the arguments passed to the parameters of
    # each son; the entry block lists what its parameters receive from outside the function
    block_params: list["VariableRef"] | None = None
    block_param_types: list["TypeSyntax"] = field(default_factory=list)
    entry_args: list["ValueListSyntax"] | None = None
    jump_args: dict[int, list["VariableRef"]] = field(default_factory=dict)
    # The dispatch site of each function value the IR refers to (None: several sites)
    dispatch_values: list[tuple["FunctionRef", "DispatchSyntax | None"]] = field(
        default_factory=list
    )
    sons: list[int] = field(default_factory=list)
    irs: list[OperationSyntax] = field(default_factory=list)
    irs_ssa: list[OperationSyntax] | None = None


@dataclass
class ModifierStatementSyntax:
    kind: str
    target: Operand
    entry: int
    nodes: list[int]
    line: int
    in_inheritance_list: bool = False


@dataclass
class FunctionSyntax:
    keyword: str
    name: str
    parameters: list[VariableDeclaration]
    returns: list[VariableDeclaration]
    line: int
    visibility: str | None = None
    flags: set[str] = field(default_factory=set)
    kind: str | None = None
    language: str | None = None
    internal_scope: list[str] = field(default_factory=list)
    declarer: str | None = None
    # The base functions it overrides
    overrides: list["FunctionRef"] = field(default_factory=list)
    variables: list[VariableDeclaration] = field(default_factory=list)
    unlisted_variables: list[VariableDeclaration] = field(default_factory=list)
    modifier_statements: list[ModifierStatementSyntax] = field(default_factory=list)
    ssa_parameters: list[VariableRef] | None = None
    ssa_returns: list[VariableRef] | None = None
    entry: int | None = None
    # Without an entry attribute, the first block is the entry
    explicit_entry: bool = False
    nodes: list[NodeSyntax] = field(default_factory=list)


@dataclass
class StructSyntax:
    name: str
    fields: list[VariableDeclaration]
    line: int
    # The declaration's name, when the text names it otherwise (name = "...")
    real_name: str | None = None


@dataclass
class EnumSyntax:
    name: str
    values: list[str]
    line: int
    # The declaration's name, when the text names it otherwise (name = "...")
    real_name: str | None = None


@dataclass
class EventSyntax:
    name: str
    params: list[VariableDeclaration]
    line: int
    anonymous: bool = False


@dataclass
class ErrorSyntax:
    name: str
    params: list[VariableDeclaration]
    line: int


@dataclass
class AliasSyntax:
    name: str
    underlying: TypeSyntax
    line: int
    # The declaration's name, when the text names it otherwise (name = "...")
    real_name: str | None = None


@dataclass
class StateVariableSyntax:
    name: str
    type: TypeSyntax
    visibility: str
    flags: set[str]
    location: str | None
    line: int
    # The integer value of a constant
    value: int | None = None


@dataclass
class Declarations:
    """Declarations shared by contracts and the top level."""

    aliases: list[AliasSyntax] = field(default_factory=list)
    structs: list[StructSyntax] = field(default_factory=list)
    enums: list[EnumSyntax] = field(default_factory=list)
    events: list[EventSyntax] = field(default_factory=list)
    errors: list[ErrorSyntax] = field(default_factory=list)
    functions: list[FunctionSyntax] = field(default_factory=list)


@dataclass
class ContractSyntax:
    name: str
    kind: str
    line: int
    real_name: str | None = None
    abstract: bool = False
    bases: list[str] = field(default_factory=list)
    linearized: list[str] | None = None
    base_constructors_called: list[str] = field(default_factory=list)
    declarations: Declarations = field(default_factory=Declarations)
    state_variables: list[StateVariableSyntax] = field(default_factory=list)
    storage_layout: int | None = None
    # Vyper: the state variables in allocation order, those of initialized modules included
    storage: list[str] | None = None


@dataclass
class PragmaSyntax:
    """slithir.pragma ["experimental", "ABIEncoderV2"]: a pragma directive's literals"""

    literals: list[str]
    line: int


@dataclass
class UsingForSyntax:
    """slithir.using [contract @L, func @f(T)] for T: a top level using for directive (for any:
    `using L for *`)"""

    # (keyword, contract name) of a library, or the reference of a function
    targets: list["tuple[str, str] | FunctionRef"]
    # None for `using L for *`
    for_type: "TypeSyntax | None"
    line: int


@dataclass
class FileSyntax:
    version: int
    language: str
    compiler_version: str
    ssa: bool = False
    # None: the solc pipeline is unknown (and for Vyper)
    via_ir: bool | None = None
    declarations: Declarations = field(default_factory=Declarations)
    constants: list[VariableDeclaration] = field(default_factory=list)
    contracts: list[ContractSyntax] = field(default_factory=list)
    pragmas: list[PragmaSyntax] = field(default_factory=list)
    usings: list[UsingForSyntax] = field(default_factory=list)
