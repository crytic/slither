"""Build the nodes and operations of one function from its SlithIR text."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from slither.core.variables.data_location import DataLocation
from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.scope import Scope
from slither.core.cfg.try_catch import TryCatchClause, TryCatchClauseKind
from slither.core.declarations import (
    Contract,
    Enum,
    Event,
    Function,
    SolidityFunction,
    SolidityVariable,
    SolidityVariableComposed,
    Structure,
)
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.dispatch import Dispatch, DispatchSite
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.function import ModifierStatements
from slither.core.declarations.solidity_variables import (
    SOLIDITY_VARIABLES,
    SOLIDITY_VARIABLES_COMPOSED,
    SolidityCustomError,
    SolidityCustomRevert,
)
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    FunctionType,
    TypeAlias,
    TypeInformation,
    UserDefinedType,
)
from slither.core.solidity_types.elementary_type import ElementaryTypeName
from slither.core.solidity_types.function_ref_type import FunctionRefType
from slither.core.solidity_types.tuple_type import TupleType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Catch,
    Condition,
    Delete,
    EventCall,
    HighLevelCall,
    Index,
    InitArray,
    InternalCall,
    InternalDynamicCall,
    Length,
    IndexRange,
    LibraryCall,
    LowLevelCall,
    Member,
    NewArray,
    NewContract,
    NewElementaryType,
    NewStructure,
    Nop,
    Operation,
    Placeholder,
    ResultKind,
    SSAResult,
    Return,
    Send,
    SolidityCall,
    Transfer,
    TypeConversion,
    Unary,
    UnaryType,
    Unpack,
)
from slither.slithir.operations.call import Call
from slither.slithir.operations.codesize import CodeSize
from slither.slithir.operations.member import MemberLeft
from slither.slithir.utils.ssa_form import IncomingValue
from slither.slithir.text.symbols import IRTextBuildError, SymbolTable, VariableType
from slither.slithir.variables.variable import SlithIRVariable
from slither.slithir.utils.utils import LVALUE, RVALUE, CallArgument
from slither.slithir.text.syntax import (
    BuiltinVariable,
    ConstantSyntax,
    DeclarationRef,
    DispatchSyntax,
    FunctionOperand,
    FunctionSyntax,
    ListOperand,
    LValueSyntax,
    NodeSyntax,
    Operand,
    OperationSyntax,
    SignatureOperand,
    TypeOperand,
    ValueListSyntax,
    VariableRef,
)
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    ReferenceVariableSSA,
    StateIRVariable,
    TemporaryVariable,
    TemporaryVariableSSA,
    TupleVariable,
    TupleVariableSSA,
)

if TYPE_CHECKING:
    from slither.core.source_mapping.source_mapping import Source

# SSA versions of state variables are shared by all the functions of a contract
StateSSATable = dict[tuple[str, int], StateIRVariable]
IRVariable = TemporaryVariable | ReferenceVariable | TupleVariable
STORAGE_PREFIX = "STORAGE_"


class FunctionBodyBuilder:
    """Resolve the variables and build the nodes and operations of one function."""

    def __init__(
        self,
        symbols: SymbolTable,
        function: Function,
        syntax: FunctionSyntax,
        state_ssa: StateSSATable,
        source: Callable[[int], "Source"],
    ) -> None:
        self.symbols = symbols
        self.function = function
        self.syntax = syntax
        self.state_ssa = state_ssa
        self.source = source
        self.locals: dict[str, LocalVariable] = {}
        self.nodes: dict[int, Node] = {}
        self._ir_variables: dict[str, IRVariable] = {}
        self._ssa_ir_variables: dict[str, IRVariable] = {}
        self._ssa_locals: dict[tuple[str, int], LocalIRVariable] = {}
        self._ssa = False
        self.current_node: Node | None = None

    ###############################################################################
    # region Variables
    ###############################################################################

    def _local(self, ref: VariableRef) -> LocalVariable:
        if ref.name in self.locals:
            return self.locals[ref.name]
        raise IRTextBuildError(f"unknown local variable %{ref.name}", ref.line)

    def _storage_placeholder(self, ref: VariableRef) -> LocalVariable:
        """The placeholder for what a storage parameter points to, created by the SSA pass."""
        base = self.locals.get(ref.name.removeprefix(STORAGE_PREFIX))
        if not ref.name.startswith(STORAGE_PREFIX) or base is None:
            raise IRTextBuildError(f"unknown local variable %{ref.name}", ref.line)
        placeholder = LocalIRVariable(base)
        placeholder.name = STORAGE_PREFIX + (base.name or "")
        placeholder.set_location(DataLocation.REFERENCE_TO_STORAGE)
        return placeholder

    def _ssa_local(self, ref: VariableRef, index: int) -> LocalIRVariable:
        key = (ref.name, index)
        if key not in self._ssa_locals:
            if ref.name in self.locals:
                variable = LocalIRVariable(self.locals[ref.name])
            else:
                variable = LocalIRVariable(self._storage_placeholder(ref))
            variable.index = index
            self._ssa_locals[key] = variable
        variable = self._ssa_locals[key]
        if ref.refers_to is not None:
            variable.refers_to = {self._refers_to_target(v, ref.line) for v in ref.refers_to}
        return variable

    def _refers_to_target(self, syntax: Operand, line: int) -> SlithIRVariable | TemporaryVariable:
        target = self.operand(syntax)
        if not isinstance(target, (SlithIRVariable, TemporaryVariable)):
            raise IRTextBuildError(
                f"refers_to: expected an SSA variable, found {type(target).__name__}", line
            )
        return target

    def _check_ssa_index(self, ref: VariableRef) -> None:
        """Local and state variables have an SSA index in SSA code, and only there."""
        if ref.index is None and self._ssa:
            raise IRTextBuildError(
                f"{ref.sigil}{ref.name} needs an SSA index in SSA code", ref.line
            )
        if ref.index is not None and not self._ssa:
            raise IRTextBuildError(
                f"{ref.sigil}{ref.name}#{ref.index} is only valid in SSA code", ref.line
            )

    def _top_level_variable(self, ref: VariableRef) -> Variable:
        if ref.name not in self.symbols.top_level_variables:
            raise IRTextBuildError(f"unknown top level variable @{ref.name}", ref.line)
        if ref.index is not None:
            raise IRTextBuildError(f"top level variable @{ref.name} has no SSA version", ref.line)
        return self.symbols.top_level_variables[ref.name]

    def _state_variable(self, ref: VariableRef) -> StateVariable:
        if ref.name not in self.symbols.state_variables:
            raise IRTextBuildError(f"unknown state variable @{ref.name}", ref.line)
        return self.symbols.state_variables[ref.name]

    def _state(self, ref: VariableRef) -> Variable:
        if "." not in ref.name:
            return self._top_level_variable(ref)
        variable = self._state_variable(ref)
        self._check_ssa_index(ref)
        if ref.index is None:
            return variable
        key = (ref.name, ref.index)
        if key not in self.state_ssa:
            ssa_variable = StateIRVariable(variable)
            ssa_variable.index = ref.index
            self.state_ssa[key] = ssa_variable
        return self.state_ssa[key]

    def _new_ir_variable(self, ref: VariableRef) -> IRVariable:
        prefix, _, number = ref.name.rpartition("_")
        if not number.isdigit():
            raise IRTextBuildError(f"invalid IR variable ${ref.name}", ref.line)
        assert self.current_node is not None
        classes: dict[str, type[IRVariable]] = {
            "TMP": TemporaryVariable,
            "REF": ReferenceVariable,
            "TUPLE": TupleVariable,
        }
        if prefix not in classes:
            raise IRTextBuildError(f"${ref.name}: expected TMP_n, REF_n or TUPLE_n", ref.line)
        return classes[prefix](self.current_node, int(number))

    def _ir_variable(self, ref: VariableRef) -> IRVariable:
        if ref.index is not None:
            raise IRTextBuildError(f"${ref.name} cannot have an SSA index", ref.line)
        if ref.name not in self._ir_variables:
            self._ir_variables[ref.name] = self._new_ir_variable(ref)
        if not self._ssa:
            return self._ir_variables[ref.name]
        if ref.name not in self._ssa_ir_variables:
            base = self._ir_variables[ref.name]
            ssa_variable: IRVariable
            if isinstance(base, ReferenceVariable):
                ssa_variable = ReferenceVariableSSA(base)
            elif isinstance(base, TupleVariable):
                ssa_variable = TupleVariableSSA(base)
            else:
                ssa_variable = TemporaryVariableSSA(base)
            self._ssa_ir_variables[ref.name] = ssa_variable
        return self._ssa_ir_variables[ref.name]

    def variable(self, ref: VariableRef) -> Variable:
        if ref.sigil == "$":
            return self._ir_variable(ref)
        if ref.sigil == "@":
            return self._state(ref)
        self._check_ssa_index(ref)
        if ref.index is None:
            return self._local(ref)
        return self._ssa_local(ref, ref.index)

    # endregion
    ###############################################################################
    # region Operands
    ###############################################################################

    def _constant(self, syntax: ConstantSyntax) -> Constant:
        if syntax.type_name not in ElementaryTypeName:
            raise IRTextBuildError(f"unknown elementary type {syntax.type_name}", syntax.line)
        constant_type = ElementaryType(syntax.type_name)
        literal = str(syntax.value)
        if isinstance(syntax.value, bool):
            literal = "true" if syntax.value else "false"
        if syntax.original is not None and syntax.subdenomination is not None:
            constant = Constant(syntax.original, constant_type, syntax.subdenomination)
        else:
            # The original text can be a folded expression (1 + 2): it is kept as written
            constant = Constant(literal, constant_type, original_value=syntax.original)
        if constant.value != syntax.value:
            raise IRTextBuildError(
                f"constant {syntax.value} does not match its literal", syntax.line
            )
        return constant

    def _builtin(self, syntax: BuiltinVariable) -> SolidityVariable:
        if syntax.name in SOLIDITY_VARIABLES_COMPOSED:
            return SolidityVariableComposed(syntax.name)
        if syntax.name in SOLIDITY_VARIABLES:
            return SolidityVariable(syntax.name)
        raise IRTextBuildError(f"unknown name {syntax.name}", syntax.line)

    def _declaration(self, syntax: DeclarationRef) -> object:
        tables: dict[str, dict[str, Contract] | dict[str, Structure] | dict[str, Enum]] = {
            "contract": self.symbols.contracts,
            "struct": self.symbols.structures,
            "enum": self.symbols.enums,
        }
        if syntax.kind in tables:
            table = tables[syntax.kind]
            if syntax.name not in table:
                raise IRTextBuildError(f"unknown {syntax.kind} {syntax.name}", syntax.line)
            return table[syntax.name]
        if syntax.kind == "solfn":
            return SolidityFunction(syntax.name)
        raise IRTextBuildError(f"{syntax.kind} references are not supported", syntax.line)

    def _signature_operand(
        self, syntax: SignatureOperand
    ) -> Event | CustomError | SolidityFunction:
        kind = "event" if syntax.kind == "event" else "error"
        target = self.symbols.signature_target(kind, syntax.ref)
        if syntax.kind == "revert":
            assert isinstance(target, CustomError)
            return SolidityCustomRevert(target)
        if syntax.kind == "error_value":
            assert isinstance(target, CustomError)
            return SolidityCustomError(target)
        return target

    def _named_operand(
        self, syntax: BuiltinVariable | DeclarationRef | FunctionOperand | SignatureOperand
    ) -> object:
        if isinstance(syntax, BuiltinVariable):
            return self._builtin(syntax)
        if isinstance(syntax, DeclarationRef):
            return self._declaration(syntax)
        if isinstance(syntax, FunctionOperand):
            return self.symbols.function(syntax.ref)
        return self._signature_operand(syntax)

    def operand(self, syntax: Operand) -> object:
        if isinstance(syntax, VariableRef):
            return self.variable(syntax)
        if isinstance(syntax, ConstantSyntax):
            return self._constant(syntax)
        if isinstance(syntax, TypeOperand):
            return self.symbols.variable_type(syntax.type)
        if isinstance(syntax, ListOperand):
            return [self.operand(item) for item in syntax.items]
        return self._named_operand(syntax)

    def _operand_of(self, syntax: Operand, expected: type | tuple[type, ...], what: str) -> object:
        value = self.operand(syntax)
        if not isinstance(value, expected):
            line = getattr(syntax, "line", None)
            raise IRTextBuildError(f"expected {what}, found {type(value).__name__}", line)
        return value

    # endregion
    ###############################################################################
    # region Operations
    ###############################################################################

    def _lvalue(self, syntax: LValueSyntax) -> Variable:
        variable = self.variable(syntax.variable)
        if syntax.type is not None:
            set_variable_type(variable, self.symbols.variable_type(syntax.type))
        return variable

    def _finish_lvalue(self, syntax: LValueSyntax, variable: Variable) -> None:
        """Restore what constructors overwrite: the printed type and the reference's target."""
        if syntax.type is not None:
            set_variable_type(variable, self.symbols.variable_type(syntax.type))
        if syntax.points_to is not None:
            if not isinstance(variable, ReferenceVariable):
                raise IRTextBuildError("only references point to a variable", syntax.variable.line)
            variable.points_to = self.operand(syntax.points_to)

    def _arguments(self, op: OperationSyntax) -> list[object]:
        return [self.operand(a) for a in op.arguments or []]

    def type_call(self, op: OperationSyntax) -> VariableType:
        # type_call only records the compiler's type string of the call: hand-written IR can
        # leave it out
        if op.type_call is None:
            return ""
        return self.symbols.variable_type(op.type_call)

    def option(self, op: OperationSyntax, key: str) -> object:
        return self.operand(op.options[key]) if key in op.options else None

    def call_target(self, op: OperationSyntax) -> object:
        """The target option of a call; a getter's state variable is never an SSA version."""
        syntax = op.options.get("target")
        if isinstance(syntax, VariableRef) and syntax.sigil == "@" and syntax.index is None:
            return self._state_variable(syntax)
        return self.option(op, "target")

    def set_call_options(self, ir: Operation, op: OperationSyntax) -> None:
        for key in ("value", "gas", "salt", "default"):
            if key in op.options:
                setattr(ir, f"call_{key}", self.operand(op.options[key]))
        if "skip_contract_check" in op.flags:
            if not isinstance(ir, HighLevelCall):
                raise IRTextBuildError(f"{op.opcode} has no skip_contract_check", op.line)
            ir.skip_contract_check = True
        if op.call_id is not None:
            if not isinstance(ir, (HighLevelCall, LowLevelCall, InternalDynamicCall, NewContract)):
                raise IRTextBuildError(f"{op.opcode} has no call_id", op.line)
            ir.call_id = op.call_id

    def build_operation(self, op: OperationSyntax) -> Operation:
        lvalue = self._lvalue(op.lvalue) if op.lvalue is not None else None
        builder = _OPERATION_BUILDERS.get(op.opcode)
        if builder is None:
            raise IRTextBuildError(f"unknown operation {op.opcode}", op.line)
        try:
            ir = builder(self, op, lvalue)
        except AssertionError as error:
            raise IRTextBuildError(f"invalid {op.opcode} operation {error}", op.line) from error
        if isinstance(ir, Call) and op.arguments is not None:
            # Call.arguments is annotated list[Variable], but call arguments are also Solidity
            # variables, types, contracts and nested lists (e.g. abi.decode's types)
            ir.arguments = self._arguments(op)  # ty: ignore[invalid-assignment]
        if op.lvalue is not None and lvalue is not None:
            self._finish_lvalue(op.lvalue, lvalue)
        for ref, (kind, values) in zip(op.result_refs, op.results, strict=True):
            ir.add_ssa_result(self._result(ref, kind, values))
        return ir

    def _result(self, ref: VariableRef, kind: str, values: ValueListSyntax) -> SSAResult:
        version = self._block_variable(ref, values.line)
        incoming = self.incoming_values(values)
        previous = incoming[0] if incoming else None
        if not isinstance(previous, (LocalIRVariable, StateIRVariable)):
            raise IRTextBuildError(
                f"the {kind} result {version} needs its previous version", values.line
            )
        result_kind = ResultKind(kind)
        if result_kind is not ResultKind.STATE:
            return SSAResult(result_kind, version, previous, incoming[1:])
        # The sources of a state result are those of the function's binding
        result = SSAResult(result_kind, version, previous)
        self.function.ssa_links.state_sources[result] = incoming[1:]
        return result

    # endregion
    ###############################################################################
    # region Nodes
    ###############################################################################

    def _scope(self, syntax: NodeSyntax, scopes: dict[tuple[bool, bool], Scope]) -> Scope:
        is_checked = self.function.is_checked if syntax.checked is None else syntax.checked
        key = (is_checked, syntax.yul)
        if key not in scopes:
            scopes[key] = Scope(is_checked, syntax.yul, self.function)
        return scopes[key]

    def create_nodes(self) -> None:
        scopes: dict[tuple[bool, bool], Scope] = {}
        file_scope = self.function.file_scope
        for syntax in self.syntax.nodes:
            if syntax.node_type not in NodeType.__members__:
                raise IRTextBuildError(f"unknown node type {syntax.node_type}", syntax.line)
            if syntax.node_id in self.nodes:
                raise IRTextBuildError(f"node {syntax.node_id} is declared twice", syntax.line)
            node = Node(
                NodeType[syntax.node_type], syntax.node_id, self._scope(syntax, scopes), file_scope
            )
            node.set_function(self.function)
            # A node of inline assembly (the yul attribute of its block)
            node.is_yul = syntax.yul
            node.set_offset(self.source(syntax.line), self.function.compilation_unit)
            node.set_is_reachable(not syntax.dead)
            self._set_node_details(node, syntax)
            self.function.add_node(node)
            self.nodes[syntax.node_id] = node
        for syntax in self.syntax.nodes:
            for son_id in syntax.sons:
                son = self.node(son_id, syntax.line)
                self.nodes[syntax.node_id].add_son(son)
                son.add_father(self.nodes[syntax.node_id])
        if self.syntax.entry is not None:
            self.function.entry_point = self.node(self.syntax.entry, self.syntax.line)

    def _set_node_details(self, node: Node, syntax: NodeSyntax) -> None:
        if syntax.declaration is not None:
            declared = self.variable(syntax.declaration)
            if not isinstance(declared, LocalVariable):
                raise IRTextBuildError("only local variables can be declared", syntax.line)
            node.add_variable_declaration(declared)
        if syntax.inline_asm is not None:
            node.add_inline_asm(syntax.inline_asm)
        if syntax.clause_kind is not None:
            node.set_try_catch_clause(self._clause(syntax))
        for value_ref, site_syntax in syntax.dispatch_values:
            value = self.symbols.function(value_ref)
            site = None if site_syntax is None else self.dispatch_site(site_syntax)
            node.set_dispatch_site(value, site)

    def dispatch_site(self, syntax: DispatchSyntax) -> DispatchSite:
        target = self.symbols.function(syntax.target)
        if not isinstance(target, FunctionContract):
            raise IRTextBuildError(f"the dispatch target {target} is not a contract's", syntax.line)
        declarer = self.symbols.contract(syntax.declarer, syntax.line)
        return DispatchSite(target, Dispatch(syntax.kind), declarer)

    def _set_dispatch(self, ir: Operation, op: OperationSyntax) -> None:
        assert op.dispatch is not None
        if not isinstance(ir, (InternalCall, HighLevelCall)):
            raise IRTextBuildError(f"{op.opcode} has no dispatch site", op.line)
        ir.dispatch = self.dispatch_site(op.dispatch)

    def _clause(self, syntax: NodeSyntax) -> TryCatchClause:
        kind_name = (syntax.clause_kind or "").upper()
        if kind_name not in TryCatchClauseKind.__members__:
            raise IRTextBuildError(f"unknown clause kind {syntax.clause_kind}", syntax.line)
        parameters: list[LocalVariable | None] = []
        for ref in syntax.clause_parameters:
            parameter = None if ref is None else self.variable(ref)
            if parameter is not None and not isinstance(parameter, LocalVariable):
                raise IRTextBuildError("clause parameters are local variables", syntax.line)
            parameters.append(parameter)
        return TryCatchClause(TryCatchClauseKind[kind_name], tuple(parameters))

    def _block_variable(self, ref: VariableRef, line: int) -> LocalIRVariable | StateIRVariable:
        variable = self.variable(ref)
        if not isinstance(variable, (LocalIRVariable, StateIRVariable)):
            raise IRTextBuildError("block parameters and arguments are SSA variables", line)
        return variable

    def _block_params(self, node: Node, syntax: NodeSyntax) -> None:
        params = [self._block_variable(ref, syntax.line) for ref in syntax.block_params or []]
        for param, type_syntax in zip(params, syntax.block_param_types, strict=True):
            declared = self.symbols.variable_type(type_syntax)
            if str(declared) != str(param.type):
                message = f"block parameter {param} has type {param.type}, not {declared}"
                raise IRTextBuildError(message, syntax.line)
        node.set_ssa_block_params(params)
        if node is self.function.entry_point:
            entry_args = [self.incoming_values(values) for values in syntax.entry_args or []]
            if len(entry_args) != len(params):
                message = f"{len(params)} entry parameters, {len(entry_args)} entry_args"
                raise IRTextBuildError(message, syntax.line)
            links = self.function.ssa_links
            links.entry = node
            links.entry_args = entry_args
        elif syntax.entry_args is not None:
            raise IRTextBuildError("entry_args outside of the entry block", syntax.line)

    def incoming_values(self, values: ValueListSyntax) -> list[IncomingValue]:
        """Values from other functions: an IR variable is typed and a reference gets its
        target here, as their definitions are elsewhere"""
        resolved = [self.operand(o) for o in values.operands]
        for position, operand_type in values.operand_types.items():
            value = resolved[position]
            if isinstance(value, Variable) and value.type is None:
                set_variable_type(value, self.symbols.variable_type(operand_type))
        for position, target in values.operand_points_to.items():
            value = resolved[position]
            if isinstance(value, ReferenceVariable) and value.points_to is None:
                value.points_to = self.operand(target)
        for value in resolved:
            if not isinstance(value, IncomingValue):
                raise IRTextBuildError(f"expected an SSA variable, got {value}", values.line)
        return [v for v in resolved if isinstance(v, IncomingValue)]

    def _jump_args(self) -> None:
        for syntax in self.syntax.nodes:
            node = self.nodes[syntax.node_id]
            self.current_node = node
            for son_id, refs in syntax.jump_args.items():
                args = [self._block_variable(ref, syntax.line) for ref in refs]
                node.set_ssa_jump_args(self.node(son_id, syntax.line), args)

    def node(self, node_id: int, line: int) -> Node:
        if node_id not in self.nodes:
            raise IRTextBuildError(f"unknown node {node_id}", line)
        return self.nodes[node_id]

    def build_modifier_statements(self) -> None:
        for statement in self.syntax.modifier_statements:
            target = self._operand_of(
                statement.target, (Function, Contract), "a modifier or contract"
            )
            entry = self.node(statement.entry, statement.line)
            nodes = [self.node(n, statement.line) for n in statement.nodes]
            if statement.kind == "modifier_call":
                if not isinstance(target, Function):
                    raise IRTextBuildError("a modifier call needs a modifier", statement.line)
                self.function.add_modifier(ModifierStatements(target, entry, nodes))
            else:
                if not isinstance(target, Contract):
                    raise IRTextBuildError(
                        "a base constructor call needs a contract", statement.line
                    )
                self.function.add_explicit_base_constructor_calls_statements(
                    ModifierStatements(target, entry, nodes, statement.in_inheritance_list)
                )

    def build_irs(self, ssa: bool) -> None:
        """Build the IR (or SSA IR) of every node."""
        self._ssa = ssa
        for syntax in self.syntax.nodes:
            node = self.nodes[syntax.node_id]
            self.current_node = node
            operations = syntax.irs_ssa if ssa else syntax.irs
            if ssa:
                self._block_params(node, syntax)
            if operations is None:
                continue
            irs: list[Operation] = []
            if ssa:
                node.irs_ssa = irs
            else:
                node.irs = irs
            for op in operations:
                ir = self.build_operation(op)
                ir.set_node(node)
                if op.dispatch is not None:
                    self._set_dispatch(ir, op)
                irs.append(ir)
        if ssa:
            self._jump_args()

    def build_ssa_signature(self) -> None:
        self._ssa = True
        self.current_node = self.function.entry_point
        for ref in self.syntax.ssa_parameters or []:
            variable = self.variable(ref)
            assert isinstance(variable, LocalIRVariable)
            self.function.add_parameter_ssa(variable)
        for ref in self.syntax.ssa_returns or []:
            variable = self.variable(ref)
            assert isinstance(variable, LocalIRVariable)
            self.function.add_return_ssa(variable)

    # endregion


def set_variable_type(variable: Variable, variable_type: VariableType) -> None:
    if isinstance(variable_type, Type) or variable_type is None:
        variable.set_type(variable_type)
    elif isinstance(variable_type, list):
        variable.set_type(TupleType([_tuple_element_type(variable, t) for t in variable_type]))
    elif isinstance(variable_type, Function) and isinstance(variable, ReferenceVariable):
        variable.set_type(FunctionRefType(variable_type))
    else:
        raise IRTextBuildError(f"{variable} cannot have type {variable_type}")


def _tuple_element_type(variable: Variable, element_type: object) -> Type:
    if not isinstance(element_type, Type):
        raise IRTextBuildError(f"{variable} cannot have a tuple element of type {element_type}")
    return element_type


###################################################################################
# region Operation constructors
###################################################################################

OperationFactory = Callable[[FunctionBodyBuilder, OperationSyntax, Variable | None], Operation]


def _fail(op: OperationSyntax, what: str, value: object) -> IRTextBuildError:
    return IRTextBuildError(f"{op.opcode}: expected {what}, found {type(value).__name__}", op.line)


def _lvalue(op: OperationSyntax, value: object) -> LVALUE:
    if not isinstance(value, LVALUE):
        raise _fail(op, "a variable that can be written", value)
    return value


def _rvalue(op: OperationSyntax, value: object) -> RVALUE:
    if not isinstance(value, RVALUE):
        raise _fail(op, "a value", value)
    return value


def _temporary(op: OperationSyntax, value: object) -> TemporaryVariable:
    if not isinstance(value, TemporaryVariable):
        raise _fail(op, "a $TMP_n result", value)
    return value


def _reference(op: OperationSyntax, value: object) -> ReferenceVariable:
    if not isinstance(value, ReferenceVariable):
        raise _fail(op, "a $REF_n result", value)
    return value


def _call_result(op: OperationSyntax, value: object) -> TemporaryVariable | TupleVariable | None:
    if value is not None and not isinstance(value, (TemporaryVariable, TupleVariable)):
        raise _fail(op, "a %n or %tuple.n result", value)
    return value


def _str_type_call(op: OperationSyntax, value: VariableType) -> str:
    if not isinstance(value, str):
        raise _fail(op, "a type_call string", value)
    return value


def _operands(b: FunctionBodyBuilder, op: OperationSyntax, count: int) -> list[object]:
    if len(op.operands) != count:
        raise IRTextBuildError(f"{op.opcode} takes {count} operands", op.line)
    return [b.operand(o) for o in op.operands]


def _single_operand(b: FunctionBodyBuilder, op: OperationSyntax) -> object:
    return _operands(b, op, 1)[0]


def _nargs(op: OperationSyntax) -> int:
    return op.nargs if op.nargs is not None else len(op.arguments or [])


def _text(op: OperationSyntax, value: str | None, what: str) -> str:
    if value is None:
        raise IRTextBuildError(f"{op.opcode} needs {what}", op.line)
    return value


def _assignment(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    lvalue = _lvalue(op, lv)
    rvalue = _single_operand(b, op)
    if not isinstance(rvalue, (RVALUE, Function, TupleVariable)):
        raise _fail(op, "a value", rvalue)
    return_type = b.symbols.variable_type(op.type) if op.type is not None else lvalue.type
    if return_type is not None and not isinstance(return_type, (Type, str)):
        raise _fail(op, "a return type", return_type)
    # The Vyper frontend builds assignments without a return type
    return Assignment(lvalue, rvalue, return_type)


def _binary_operand(op: OperationSyntax, value: object) -> RVALUE | Function:
    if isinstance(value, Function):
        return value
    return _rvalue(op, value)


def _binary(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    left, right = _operands(b, op, 2)
    operator = BinaryType.get_type(_text(op, op.operator, "an operator"))
    lvalue = _lvalue(op, lv)
    return Binary(lvalue, _binary_operand(op, left), _binary_operand(op, right), operator)


def _unary(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    value = _rvalue(op, _single_operand(b, op))
    operator = UnaryType.get_type(_text(op, op.operator, "an operator"), True)
    return Unary(_temporary(op, lv), value, operator)


def _member(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    left, right = _operands(b, op, 2)
    if not isinstance(left, MemberLeft):
        raise _fail(op, "a variable or declaration", left)
    if not isinstance(right, Constant):
        raise _fail(op, "a member name constant", right)
    ir = Member(left, right, _reference(op, lv))
    b.set_call_options(ir, op)
    return ir


def _index(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    left, right = _operands(b, op, 2)
    if not isinstance(left, Variable):
        raise _fail(op, "a variable", left)
    return Index(_reference(op, lv), left, _rvalue(op, right))


def _return_value(op: OperationSyntax, value: object) -> RVALUE | TupleVariable | Function:
    if isinstance(value, (TupleVariable, Function)):
        return value
    return _rvalue(op, value)


def _return(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    values: list[RVALUE | TupleVariable | Function | None] = [
        _return_value(op, b.operand(o)) for o in op.operands
    ]
    return Return(values if values else None)


def _event(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    return EventCall(_text(op, op.name, "an event name"), op.names)


def _internal_call(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    function = _single_operand(b, op)
    if not isinstance(function, Function):
        raise _fail(op, "a function", function)
    type_call = _str_type_call(op, b.type_call(op))
    return InternalCall(function, _nargs(op), _call_result(op, lv), type_call, op.names)


def _high_level_call(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    destination = _single_operand(b, op)
    name = Constant(_text(op, op.name, "a function name"))
    type_call = _str_type_call(op, b.type_call(op))
    ir: HighLevelCall
    if op.opcode == "LIBRARY_CALL":
        if not isinstance(destination, Contract):
            raise _fail(op, "a library", destination)
        ir = LibraryCall(destination, name, _nargs(op), _call_result(op, lv), type_call, op.names)
    else:
        if not isinstance(destination, (Variable, SolidityVariable)):
            raise _fail(op, "a variable", destination)
        ir = HighLevelCall(destination, name, _nargs(op), _call_result(op, lv), type_call, op.names)
    target = b.call_target(op)
    if target is not None:
        if not isinstance(target, (Function, StateVariable)):
            raise _fail(op, "a function or state variable target", target)
        ir.set_target(target)
    b.set_call_options(ir, op)
    return ir


def _low_level_call(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    destination = _single_operand(b, op)
    if not isinstance(destination, (Variable, SolidityVariable)):
        raise _fail(op, "a variable", destination)
    # A tuple (success, data), or the success flag of a Vyper raw_call that does not revert
    result = _call_result(op, lv)
    if result is None:
        raise _fail(op, "a %tuple.n or %n result", lv)
    name = Constant(_text(op, op.name, "a function name"))
    type_call = _str_type_call(op, b.type_call(op))
    ir = LowLevelCall(destination, name, _nargs(op), result, type_call)
    b.set_call_options(ir, op)
    return ir


def _solidity_call(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    function = _single_operand(b, op)
    if not isinstance(function, SolidityFunction):
        raise _fail(op, "a Solidity function", function)
    if op.type is not None:
        return_type = b.symbols.variable_type(op.type)
        if not isinstance(return_type, list):
            raise _fail(op, "a list of return types", return_type)
        function.return_type = [_return_type_item(op, t) for t in return_type]
    type_call = b.type_call(op)
    solidity_type_call: str | list[TypeInformation | ElementaryType]
    if isinstance(type_call, list):
        solidity_type_call = [_elementary(op, t) for t in type_call]
    elif isinstance(type_call, str):
        solidity_type_call = type_call
    else:
        raise _fail(op, "a type_call", type_call)
    result = None if lv is None else _lvalue(op, lv)
    ir = SolidityCall(function, _nargs(op), result, solidity_type_call, op.names)
    ir.revert_on_failure = "no_revert_on_failure" not in op.flags
    return ir


def _return_type_item(op: OperationSyntax, value: object) -> TypeInformation | ElementaryType:
    if not isinstance(value, (TypeInformation, ElementaryType)):
        raise _fail(op, "an elementary type or type()", value)
    return value


def _elementary(op: OperationSyntax, value: object) -> ElementaryType:
    if not isinstance(value, ElementaryType):
        raise _fail(op, "an elementary type", value)
    return value


def _dynamic_call(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    function = _single_operand(b, op)
    if not isinstance(function, Variable):
        raise _fail(op, "a function variable", function)
    function_type = b.symbols.variable_type(op.type) if op.type is not None else None
    if not isinstance(function_type, FunctionType):
        raise _fail(op, "a function type", function_type)
    result = _call_result(op, lv)
    if isinstance(result, TupleVariable):
        raise _fail(op, "a $TMP_n result", result)
    ir = InternalDynamicCall(result, function, function_type)
    b.set_call_options(ir, op)
    return ir


def _send(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    destination = _single_operand(b, op)
    if not isinstance(destination, (Variable, SolidityVariable)):
        raise _fail(op, "a destination", destination)
    value = _rvalue(op, b.option(op, "value"))
    if op.opcode == "SEND":
        return Send(destination, value, _temporary(op, lv))
    return Transfer(destination, value)


def _convert(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    value = _single_operand(b, op)
    if not isinstance(value, (RVALUE, Contract)):
        raise _fail(op, "a value", value)
    target = b.symbols.variable_type(op.type) if op.type is not None else None
    if not isinstance(target, (TypeAlias, UserDefinedType, ElementaryType, ArrayType)):
        raise _fail(op, "a conversion type", target)
    return TypeConversion(_temporary(op, lv), value, target)


def _unpack(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    value = _single_operand(b, op)
    if not isinstance(value, TupleVariable):
        raise _fail(op, "a tuple", value)
    if op.number is None:
        raise IRTextBuildError("UNPACK needs an index", op.line)
    return Unpack(_lvalue(op, lv), value, op.number)


def _new_array(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    array_type = b.symbols.variable_type(op.type) if op.type is not None else None
    if not isinstance(array_type, ArrayType):
        raise _fail(op, "an array type", array_type)
    return NewArray(array_type, _temporary(op, lv))


def _new_elementary(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    new_type = b.symbols.variable_type(op.type) if op.type is not None else None
    return NewElementaryType(_elementary(op, new_type), _lvalue(op, lv))


def _new_struct(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    name = _text(op, op.name, "a structure")
    if name not in b.symbols.structures:
        raise IRTextBuildError(f"unknown structure {name}", op.line)
    return NewStructure(b.symbols.structures[name], _lvalue(op, lv), op.names)


def _new_contract(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    contract = b.symbols.contract(_text(op, op.name, "a contract"), op.line)
    ir = NewContract(UserDefinedType(contract), _temporary(op, lv), op.names)
    b.set_call_options(ir, op)
    return ir


def _placeholder(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    if lv is not None:
        raise IRTextBuildError("a placeholder has no lvalue", op.line)
    return Placeholder()


def _length(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    value = _single_operand(b, op)
    if not isinstance(value, (Variable, SolidityVariable)):
        raise _fail(op, "a variable", value)
    return Length(value, _reference(op, lv))


def _index_range(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    bounds = [b.option(op, key) for key in ("start", "end")]
    start, end = (None if v is None else _rvalue(op, v) for v in bounds)
    return IndexRange(_lvalue(op, lv), _rvalue(op, _single_operand(b, op)), start, end)


def _codesize(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    return CodeSize(_rvalue(op, _single_operand(b, op)), _reference(op, lv))


def _delete(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    return Delete(_lvalue(op, lv), _lvalue(op, _single_operand(b, op)))


def _condition(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    return Condition(_rvalue(op, _single_operand(b, op)))


def _init_array(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    values = _single_operand(b, op)
    if not isinstance(values, list):
        raise _fail(op, "a list of values", values)
    return InitArray([_init_value(op, v) for v in values], _lvalue(op, lv))


def _init_value(op: OperationSyntax, value: object) -> CallArgument:
    """An element of an array literal: a value, an internal function or a nested literal"""
    if isinstance(value, list):
        return [_init_value(op, v) for v in value]
    if isinstance(value, Function):
        return value
    return _rvalue(op, value)


def _nop(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    return Nop()


def _catch(b: FunctionBodyBuilder, op: OperationSyntax, lv: Variable | None) -> Operation:
    kinds = {kind.value: kind for kind in TryCatchClauseKind}
    kind = kinds.get(op.name or "")
    if kind is None or kind is TryCatchClauseKind.SUCCESS:
        raise IRTextBuildError(f"unknown catch kind {op.name}", op.line)
    if lv is not None and not isinstance(lv, LocalVariable):
        raise _fail(op, "a local variable", lv)
    return Catch(lv, kind)


_OPERATION_BUILDERS: dict[str, OperationFactory] = {
    "ASSIGN": _assignment,
    "BINARY": _binary,
    "UNARY": _unary,
    "INDEX": _index,
    "MEMBER": _member,
    "LENGTH": _length,
    "INDEX_RANGE": _index_range,
    "CODESIZE": _codesize,
    "DELETE": _delete,
    "CONDITION": _condition,
    "RETURN": _return,
    "EMIT": _event,
    "INIT_ARRAY": _init_array,
    "INTERNAL_CALL": _internal_call,
    "INTERNAL_DYNAMIC_CALL": _dynamic_call,
    "HIGH_LEVEL_CALL": _high_level_call,
    "LIBRARY_CALL": _high_level_call,
    "LOW_LEVEL_CALL": _low_level_call,
    "SOLIDITY_CALL": _solidity_call,
    "SEND": _send,
    "TRANSFER": _send,
    "CONVERT": _convert,
    "UNPACK": _unpack,
    "NEW_ARRAY": _new_array,
    "NEW_CONTRACT": _new_contract,
    "NEW_STRUCT": _new_struct,
    "NEW_ELEMENTARY": _new_elementary,
    "PLACEHOLDER": _placeholder,
    "NOP": _nop,
    "CATCH": _catch,
}

# endregion
