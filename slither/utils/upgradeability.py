from slither.analyses.data_dependency.data_dependency import get_dependencies
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import (
    Contract,
    Function,
    SolidityVariable,
)
from slither.core.solidity_types import (
    ElementaryType,
)
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    HighLevelCall,
    LowLevelCall,
    SolidityCall,
)
from slither.tools.read_storage.read_storage import SlotInfo, SlitherReadStorage
from slither.tools.read_storage.utils import coerce_int
from slither.utils.encoding import encode_ir_for_upgradeability_compare
from slither.utils.source_mapping import source_of
from slither.slithir.variables import Constant, TemporaryVariable
from slither.analyses.constant_value import constant_state_variable, fold_initializer
from slither.core.declarations.binding import CallKind


class TaintedExternalContract:
    def __init__(self, contract: "Contract") -> None:
        self._contract: Contract = contract
        self._tainted_functions: list[Function] = []
        self._tainted_variables: list[StateVariable] = []

    @property
    def contract(self) -> Contract:
        return self._contract

    @property
    def tainted_functions(self) -> list[Function]:
        return self._tainted_functions

    def add_tainted_function(self, f: Function) -> None:
        self._tainted_functions.append(f)

    @property
    def tainted_variables(self) -> list[StateVariable]:
        return self._tainted_variables

    def add_tainted_variable(self, v: StateVariable) -> None:
        self._tainted_variables.append(v)


def compare(
    v1: Contract, v2: Contract, include_external: bool = False
) -> tuple[
    list[StateVariable],
    list[StateVariable],
    list[StateVariable],
    list[Function],
    list[Function],
    list[Function],
    list[TaintedExternalContract],
]:
    """
    Compares two versions of a contract. Most useful for upgradeable (logic) contracts,
    but does not require that Contract.is_upgradeable returns true for either contract.

    Args:
        v1: Original version of (upgradeable) contract
        v2: Updated version of (upgradeable) contract
        include_external: Optional flag to enable cross-contract external taint analysis

    Returns:
        missing-vars-in-v2: list[StateVariable],
        new-variables: list[StateVariable],
        tainted-variables: list[StateVariable],
        new-functions: list[Function],
        modified-functions: list[Function],
        tainted-functions: list[Function]
        tainted-contracts: list[TaintedExternalContract]
    """

    order_vars1 = v1.storage_variables_ordered + v1.transient_variables_ordered
    order_vars2 = v2.storage_variables_ordered + v2.transient_variables_ordered
    missing_vars_in_v2: list[StateVariable] = []
    new_variables: list[StateVariable] = []
    tainted_variables: list[StateVariable] = []
    tainted_functions: list[Function] = []

    # Since this is not a detector, include any missing variables in the v2 contract
    if len(order_vars2) < len(order_vars1):
        missing_vars_in_v2.extend(get_missing_vars(v1, v2))

    # Find all new and modified functions in the v2 contract
    new_functions, modified_functions = _new_and_modified_functions(v1, v2)
    new_modified_functions = new_functions + modified_functions
    new_modified_function_vars = [
        var for function in new_modified_functions for var in function.all_state_variables_written()
    ]

    # Find all unmodified functions that call a modified function or read/write the
    # same state variable(s) as a new/modified function, i.e., tainted functions
    for function in v2.functions:
        if (
            function in new_modified_functions
            or function.is_constructor
            or function.name.startswith("slither")
        ):
            continue
        modified_calls = [
            func
            for func in new_modified_functions
            if func in [c.target for c in function.calls if c.kind is CallKind.INTERNAL]
        ]
        tainted_vars = [
            var
            for var in dict.fromkeys(new_modified_function_vars)
            if var in function.all_state_variables_read() + function.all_state_variables_written()
            and not var.is_constant
            and not var.is_immutable
        ]
        if len(modified_calls) > 0 or len(tainted_vars) > 0:
            tainted_functions.append(function)

    # Find all new or tainted variables, i.e., variables that are written by a new/modified/tainted function
    for var in order_vars2:
        written_by = v2.get_functions_writing_to_variable(var)
        if next((v for v in v1.state_variables_ordered if v.name == var.name), None) is None:
            new_variables.append(var)
        elif any(func in written_by for func in new_modified_functions + tainted_functions):
            tainted_variables.append(var)

    tainted_contracts: list[TaintedExternalContract] = []
    if include_external:
        # Find all external contracts and functions called by new/modified/tainted functions
        tainted_contracts = tainted_external_contracts(
            new_functions + modified_functions + tainted_functions
        )

    return (
        missing_vars_in_v2,
        new_variables,
        tainted_variables,
        new_functions,
        modified_functions,
        tainted_functions,
        tainted_contracts,
    )


def _new_and_modified_functions(
    v1: Contract, v2: Contract
) -> tuple[list[Function], list[Function]]:
    """Functions of v2 that are new, and that are modified since v1"""
    func_sigs2 = [function.solidity_signature for function in v2.functions]
    new_functions: list[Function] = []
    modified_functions: list[Function] = []
    for sig in func_sigs2:
        function = v2.get_function_from_signature(sig)
        orig_function = v1.get_function_from_signature(sig)
        if function is None:
            # sig comes from v2.functions
            continue
        # orig_function is None when v1 has no function with this signature
        if orig_function is None:
            new_functions.append(function)
        elif not function.is_constructor_variables and is_function_modified(
            orig_function, function
        ):
            modified_functions.append(function)
    return new_functions, modified_functions


def tainted_external_contracts(funcs: list[Function]) -> list[TaintedExternalContract]:
    """
    Takes a list of functions from one contract, finds any calls in these to functions in external contracts,
    and determines which variables and functions in the external contracts are tainted by these external calls.
    Args:
        funcs: a list of Function objects to search for external calls.

    Returns:
        TaintedExternalContract() (
            contract: Contract,
            tainted_functions: List[TaintedFunction],
            tainted_variables: List[TaintedVariable]
        )
    """
    tainted_contracts: dict[str, TaintedExternalContract] = {}
    tainted_list: list[TaintedExternalContract] = []

    for func in funcs:
        for call in func.all_calls():
            ir = call.operation
            contract = call.target_contract
            if not isinstance(ir, HighLevelCall) or contract is None:
                continue
            target = ir.called_function
            if contract.is_library:
                # Not interested in library calls
                continue
            if contract.name not in tainted_contracts:
                # A contract may be tainted by multiple function calls - only make one TaintedExternalContract object
                tainted_contracts[contract.name] = TaintedExternalContract(contract)
            if (
                isinstance(target, Function)
                and target not in funcs
                and target not in (f for f in tainted_contracts[contract.name].tainted_functions)
                and not (target.is_constructor or target.is_fallback or target.is_receive)
            ):
                # Found a high-level call to a new tainted function
                tainted_contracts[contract.name].add_tainted_function(target)
                for var in target.all_state_variables_written():
                    # Consider as tainted all variables written by the tainted function
                    if var not in (v for v in tainted_contracts[contract.name].tainted_variables):
                        tainted_contracts[contract.name].add_tainted_variable(var)
            elif (
                isinstance(target, StateVariable)
                and target not in (v for v in tainted_contracts[contract.name].tainted_variables)
                and target.is_stored
            ):
                # Found a new high-level call to a public state variable getter
                tainted_contracts[contract.name].add_tainted_variable(target)
    for c in tainted_contracts.values():
        tainted_list.append(c)
        contract = c.contract
        variables = c.tainted_variables
        for var in variables:
            # For each tainted variable, consider as tainted any function that reads or writes to it
            read_write = set(
                contract.get_functions_reading_from_variable(var)
                + contract.get_functions_writing_to_variable(var)
            )
            for f in read_write:
                if f not in tainted_contracts[contract.name].tainted_functions and not (
                    f.is_constructor or f.is_fallback or f.is_receive
                ):
                    c.add_tainted_function(f)
    return tainted_list


def tainted_inheriting_contracts(
    tainted_contracts: list[TaintedExternalContract], contracts: list[Contract] | None = None
) -> list[TaintedExternalContract]:
    """
    Takes a list of TaintedExternalContract obtained from tainted_external_contracts, and finds any contracts which
    inherit a tainted contract, as well as any functions that call tainted functions or read tainted variables in
    the inherited contract.
    Args:
        tainted_contracts: the list obtained from `tainted_external_contracts` or `compare`.
        contracts: (optional) the list of contracts to check for inheritance. If not provided, defaults to
                    `contract.compilation_unit.contracts` for each contract in tainted_contracts.

    Returns:
        An updated list of TaintedExternalContract, including all from the input list.
    """
    for tainted in tainted_contracts:
        contract = tainted.contract
        check_contracts = (
            contracts if contracts is not None else contract.compilation_unit.contracts
        )
        # We are only interested in checking contracts that inherit a tainted contract
        check_contracts = [
            c
            for c in check_contracts
            if c.name not in [t.contract.name for t in tainted_contracts]
            and contract.name in [i.name for i in c.inheritance]
        ]
        for c in check_contracts:
            new_taint = TaintedExternalContract(c)
            for f in c.functions_declared:
                # Search for functions that call an inherited tainted function or access an inherited tainted variable
                internal_calls = [
                    call.target
                    for call in f.all_calls()
                    if call.kind is CallKind.INTERNAL and isinstance(call.target, Function)
                ]
                if any(
                    call.canonical_name == t.canonical_name
                    for t in tainted.tainted_functions
                    for call in internal_calls
                ) or any(
                    var.canonical_name == t.canonical_name
                    for t in tainted.tainted_variables
                    for var in f.all_state_variables_read() + f.all_state_variables_written()
                ):
                    new_taint.add_tainted_function(f)
            for f in new_taint.tainted_functions:
                # For each newly found tainted function, consider as tainted any variable it writes to
                for var in f.all_state_variables_written():
                    if var not in (
                        v for v in tainted.tainted_variables + new_taint.tainted_variables
                    ):
                        new_taint.add_tainted_variable(var)
            for var in new_taint.tainted_variables:
                # For each newly found tainted variable, consider as tainted any function that reads or writes to it
                read_write = set(
                    contract.get_functions_reading_from_variable(var)
                    + contract.get_functions_writing_to_variable(var)
                )
                for f in read_write:
                    if f not in (
                        t for t in tainted.tainted_functions + new_taint.tainted_functions
                    ) and not (f.is_constructor or f.is_fallback or f.is_receive):
                        new_taint.add_tainted_function(f)
            if len(new_taint.tainted_functions) > 0:
                tainted_contracts.append(new_taint)
    return tainted_contracts


def get_missing_vars(v1: Contract, v2: Contract) -> list[StateVariable]:
    """
    Gets all non-constant/immutable StateVariables that appear in v1 but not v2
    Args:
        v1: Contract version 1
        v2: Contract version 2

    Returns:
        List of StateVariables from v1 missing in v2
    """
    results: list[StateVariable] = []
    order_vars1 = v1.storage_variables_ordered + v1.transient_variables_ordered
    order_vars2 = v2.storage_variables_ordered + v2.transient_variables_ordered
    if len(order_vars2) < len(order_vars1):
        for variable in order_vars1:
            if variable.name not in [v.name for v in order_vars2]:
                results.append(variable)
    return results


def is_function_modified(f1: Function, f2: Function) -> bool:
    """
    Compares two versions of a function, and returns True if the function has been modified.
    First checks whether the functions' content hashes are equal to quickly rule out identical functions.
    Walks the CFGs and compares IR operations if hashes differ to rule out false positives, i.e., from changed comments.

    Args:
        f1: Original version of the function
        f2: New version of the function

    Returns:
        True if the functions differ, otherwise False
    """
    # If the function content hashes are the same, no need to investigate the function further
    if source_of(f1).content_hash == source_of(f2).content_hash:
        return False
    # If the hashes differ, it is possible a change in a name or in a comment could be the only difference
    # So we need to resort to walking through the CFG and comparing the IR operations
    queue_f1 = [f1.entry_point]
    queue_f2 = [f2.entry_point]
    visited = []
    while len(queue_f1) > 0 and len(queue_f2) > 0:
        node_f1 = queue_f1.pop(0)
        node_f2 = queue_f2.pop(0)
        visited.extend([node_f1, node_f2])
        queue_f1.extend(son for son in node_f1.sons if son not in visited)
        queue_f2.extend(son for son in node_f2.sons if son not in visited)
        if len(node_f1.irs) != len(node_f2.irs):
            return True
        for i, ir in enumerate(node_f1.irs):
            if encode_ir_for_upgradeability_compare(ir) != encode_ir_for_upgradeability_compare(
                node_f2.irs[i]
            ):
                return True
    return False


def get_proxy_implementation_slot(proxy: Contract) -> SlotInfo | None:
    """
    Gets information about the storage slot where a proxy's implementation address is stored.
    Args:
        proxy: A Contract object (proxy.is_upgradeable_proxy should be true).

    Returns:
        (`SlotInfo`) | None : A dictionary of the slot information.
    """

    delegate = get_proxy_implementation_var(proxy)
    if isinstance(delegate, StateVariable):
        if delegate.is_stored:
            srs = SlitherReadStorage([proxy], 20)
            return srs.get_storage_slot(delegate, proxy)
        if delegate.is_constant and str(delegate.type) == "bytes32":
            return _constant_slot_info(delegate)
    return None


def _constant_slot_info(slot_variable: StateVariable) -> SlotInfo | None:
    """
    Slot of the implementation address held by a bytes32 constant, folding a computed slot
    such as bytes32(uint256(keccak256("eip1967.proxy.implementation")) - 1).
    """
    if slot_variable.name is None:
        return None
    folded = fold_initializer(slot_variable, "bytes32")
    if folded is None:
        return None
    slot = coerce_int(folded.value)
    return SlotInfo(name=slot_variable.name, type_string="address", slot=slot, size=160, offset=0)


def get_proxy_implementation_var(proxy: Contract) -> Variable | SolidityVariable | None:
    """
    Gets the Variable that stores a proxy's implementation address. Uses data dependency to trace any LocalVariable
    that is passed into a delegatecall as the target address back to its data source, ideally a StateVariable.
    Can return a newly created StateVariable if an `sload` from a hardcoded storage slot is found in assembly.
    Args:
        proxy: A Contract object (proxy.is_upgradeable_proxy should be true).

    Returns:
        (`Variable`) | None : The variable, ideally a StateVariable, which stores the proxy's implementation address.
    """
    if not proxy.is_upgradeable_proxy or not proxy.fallback_function:
        return None

    delegate = find_delegate_in_fallback(proxy)
    if isinstance(delegate, LocalVariable):
        dependencies = get_dependencies(delegate, proxy)
        try:
            delegate = next(var for var in dependencies if isinstance(var, StateVariable))
        except StopIteration:
            # A local loaded from a hardcoded slot in assembly: the slot, as a state variable
            loaded = _slot_loaded_into(delegate, proxy)
            return loaded if loaded is not None else delegate
    return delegate


def _assigned_value(node: Node, value: object) -> object:
    """The variable node assigns value to (`x := sload(slot)`), or value itself"""
    for ir in node.irs_of(Assignment):
        if ir.rvalue is value:
            return ir.lvalue
    return value


def _slot_loaded_into(local: LocalVariable, proxy: Contract) -> StateVariable | None:
    """A state variable standing for the hardcoded slot an assembly `local := sload(0x..)` (or
    `let local := sload(0x..)`) loads in the proxy's fallback, if any."""
    fallback = proxy.fallback_function
    if fallback is None:
        return None
    for node in fallback.all_nodes():
        for ir in node.irs_of(SolidityCall):
            if not ir.function.name.startswith("sload(") or not ir.arguments:
                continue
            if _assigned_value(node, ir.lvalue) is not local:
                continue
            slot = ir.arguments[0]
            text = str(slot.original_value) if isinstance(slot, Constant) else ""
            if len(text) == 66:
                # Named as in the source (the Yul local's name is made unique)
                source = local.source_mapping
                name = (source.content if source is not None else None) or local.name
                return create_state_variable_from_slot(text, name=name)
    return None


def find_delegate_in_fallback(proxy: Contract) -> Variable | SolidityVariable | None:
    """
    Searches a proxy's fallback function for a delegatecall, then extracts the Variable being passed in as the target.
    Can return a newly created StateVariable if an `sload` from a hardcoded storage slot is found in assembly.
    Should typically be called by get_proxy_implementation_var(proxy).
    Args:
        proxy: A Contract object (should have a fallback function).

    Returns:
        (`Variable`) | None : The variable being passed as the destination argument in a delegatecall in the fallback.
    """
    delegate: Variable | SolidityVariable | None = None
    fallback = proxy.fallback_function
    if fallback is None:
        return None
    for binding, node in fallback.all_bound_nodes():
        ir_delegate = _delegatecall_destination_in_irs(node)
        if ir_delegate is not None:
            delegate = ir_delegate
        if delegate is not None:
            break
        if (
            node.type == NodeType.ASSEMBLY
            and isinstance(node.inline_asm, str)
            and "delegatecall" in node.inline_asm
        ):
            delegate = extract_delegate_from_asm(proxy, binding, node)
        elif node.type == NodeType.EXPRESSION:
            found, dest = _yul_delegatecall_destination(node)
            if not found:
                continue
            if isinstance(dest, int):
                # sload of a slot number: the state variable stored there
                delegate = _state_variable_at_slot(proxy, dest)
            elif isinstance(dest, str):
                # Storage slot is not declared as a constant, but rather is hardcoded in the
                # assembly, so create a new StateVariable to represent it.
                delegate = create_state_variable_from_slot(dest)
            else:
                delegate = dest
            break
    return delegate


def _delegatecall_destination_in_irs(node: Node) -> Variable | None:
    """Variable passed as destination to the last delegatecall of the node's IR"""
    delegate: Variable | None = None
    for ir in node.irs_of(LowLevelCall):
        if ir.function_name == "delegatecall" and isinstance(ir.destination, Variable):
            delegate = ir.destination
    return delegate


def _yul_delegatecall_destination(node: Node) -> tuple[bool, Variable | int | str | None]:
    """Destination of a Yul `delegatecall(gas(), dest, ...)` of the node: (found, the variable,
    the slot number or the hardcoded bytes32 slot `dest` loads with sload, None when it is
    neither)"""
    for ir in node.irs_of(SolidityCall):
        if not ir.function.name.startswith("delegatecall(") or len(ir.arguments) < 2:
            continue
        dest = _loaded_slot(node, ir.arguments[1])
        if isinstance(dest, Constant):
            slot = str(dest.original_value)
            if slot.isnumeric():
                return True, int(slot)
            # 32 bytes = 64 chars + "0x" = 66 chars
            return (True, slot) if len(slot) == 66 else (False, None)
        if isinstance(dest, TemporaryVariable):
            # A computed destination
            return False, None
        return True, dest if isinstance(dest, Variable) else None
    return False, None


def _loaded_slot(node: Node, value: object) -> object:
    """The slot operand of the sload of the node defining value, or value itself"""
    for ir in node.irs_of(SolidityCall):
        if ir.lvalue is value and ir.function.name.startswith("sload("):
            return ir.arguments[0]
    return value


def extract_delegate_from_asm(contract: Contract, binding: Function, node: Node) -> Variable | None:
    """
    Finds a Variable with a name matching the argument passed into a delegatecall, when all we have is an Assembly node
    with a block of code as one long string. Usually only the case for solc versions < 0.6.0.
    Can return a newly created StateVariable if an `sload` from a hardcoded storage slot is found in assembly.
    Should typically be called by find_delegate_in_fallback(proxy).
    Args:
        contract: The parent Contract.
        binding: The function the node runs in.
        node: The Assembly Node (i.e., node.type == NodeType.ASSEMBLY)

    Returns:
        (`Variable`) | None : The variable being passed as the destination argument in a delegatecall in the fallback.
    """
    asm_split = str(node.inline_asm).split("\n")
    asm = next(line for line in asm_split if "delegatecall" in line)
    params = asm.split("call(")[1].split(", ")
    dest = params[1]
    if dest.endswith(")") and not dest.startswith("sload("):
        dest = params[2]
    if dest.startswith("sload("):
        dest = dest.replace(")", "(").split("(")[1]
        if dest.startswith("0x"):
            return create_state_variable_from_slot(dest)
        if dest.isnumeric():
            slot_idx = int(dest)
            return _state_variable_at_slot(contract, slot_idx)
        for v in binding.variables_read_or_written:
            if v.name == dest:
                if isinstance(v, LocalVariable):
                    initial = _state_variable_initializer(node.function, v)
                    if initial is not None:
                        v = initial
                        # Fall through, return constant storage slot
                if isinstance(v, StateVariable) and v.is_constant:
                    return v
    if "_fallback_asm" in dest or "_slot" in dest:
        dest = dest.split("_")[0]
    return find_delegate_from_name(contract, dest, binding)


def _state_variable_initializer(function: Function, local: LocalVariable) -> StateVariable | None:
    """The state variable local is declared with, as in `bytes32 slot = SLOT;`"""
    for node in function.nodes:
        if node.variable_declaration is not local:
            continue
        assignments = [ir for ir in node.irs if isinstance(ir, Assignment) and ir.lvalue is local]
        if len(node.irs) == 1 and len(assignments) == 1:
            rvalue = assignments[0].rvalue
            return rvalue if isinstance(rvalue, StateVariable) else None
    return None


def find_delegate_from_name(
    contract: Contract, dest: str, parent_func: Function
) -> Variable | None:
    """
    Searches for a variable with a given name, starting with StateVariables declared in the contract, followed by
    LocalVariables in the parent function, either declared in the function body or as parameters in the signature.
    Can return a newly created StateVariable if an `sload` from a hardcoded storage slot is found in assembly.
    Args:
        contract: The Contract object to search.
        dest: The variable name to search for.
        parent_func: The Function object to search.

    Returns:
        (`Variable`) | None : The variable with the matching name, if found
    """
    for sv in contract.state_variables:
        if sv.name == dest:
            return sv
    for lv in parent_func.local_variables:
        if lv.name == dest:
            return lv
    for pv in parent_func.parameters + parent_func.returns:
        if pv.name == dest:
            return pv
    if parent_func.contains_assembly:
        for node in parent_func.all_nodes():
            if node.type == NodeType.ASSEMBLY and isinstance(node.inline_asm, str):
                asm = next(
                    (
                        s
                        for s in node.inline_asm.split("\n")
                        if f"{dest}:=sload(" in s.replace(" ", "")
                    ),
                    None,
                )
                if asm is not None:
                    slot = asm.split("sload(")[1].split(")")[0]
                    if slot.startswith("0x"):
                        return create_state_variable_from_slot(slot, name=dest)
                    try:
                        slot_idx = int(slot)
                        return _state_variable_at_slot(contract, slot_idx)
                    except TypeError:
                        continue
    return None


def _state_variable_at_slot(contract: Contract, index: int) -> StateVariable | None:
    """The state variable of contract laid out at the start of slot index."""
    return next(
        (
            v
            for v in contract.state_variables_ordered
            if SlitherReadStorage.get_variable_info(contract, v)[0] == index
        ),
        None,
    )


def create_state_variable_from_slot(slot: str, name: str | None = None) -> StateVariable | None:
    """
    Creates a new StateVariable object to wrap a hardcoded storage slot found in assembly.
    Args:
        slot: The storage slot hex string.
        name: Optional name for the variable. The slot string is used if name is not provided.

    Returns:
        A newly created constant StateVariable of type bytes32, with the slot as the variable's expression and name,
        if slot matches the length and prefix of a bytes32. Otherwise, returns None.
    """
    if len(slot) == 66 and slot.startswith("0x"):  # 32 bytes = 64 chars + "0x" = 66 chars
        # Storage slot is not declared as a constant, but rather is hardcoded in the assembly,
        # so create a new StateVariable to represent it.
        variable_name = slot if name is None else name
        return constant_state_variable(variable_name, slot, ElementaryType("bytes32"))
    # This should probably also handle hashed strings, but for now return None
    return None
