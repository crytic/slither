# Upgrade notes

These notes list the changes in the next release that can break scripts, plugins or custom
detectors written against Slither 0.11.6, and what to use instead.

## Breaking changes

### Vyper < 0.4 is no longer supported

The Vyper frontend was rewritten for the typed AST and the module system of Vyper 0.4. Compiling
an older contract fails with an error naming the installed version. Use Slither 0.11.6 to analyze
Vyper 0.3.x contracts.

The internal classes of `slither.vyper_parsing` changed with the rewrite: `NodeVyper`,
`LocalVariableVyper`, `EventVariableVyper`, `StructureVariableVyper`, the `parse_*`
functions of `slither.vyper_parsing.ast.ast` and the `ContractVyper.parse_*` methods are gone.
Code that reads the core model (`Contract`, `Function`, `Node`) is not affected.

### Analyses are computed on demand

Loading a target builds the IR and the SSA (the passes of `slither.pipeline`) and stops there.
The data dependency, the storage pointer analysis and the other analyses run when first used,
through the compilation unit's analysis manager (`compilation_unit.analyses`). `is_dependent`,
`get_dependencies`, `is_tainted`, the read/write sets of functions and nodes and the context keys
of the data dependency (`KEY_SSA`, `KEY_INPUT`, ...) request them, so code using them is not
affected. What changed:

| Before | Now |
| --- | --- |
| `SlitherCompilationUnit.finish_ssa` | the `ssa-link` pass, `slither.pipeline.link_ssa` |
| `compute_dependency(unit)` after loading | `unit.analyses.get(DATA_DEPENDENCY)` (computed on first use) |
| `compute_storage_pointers(unit)`, `function.context[KEY]` of `storage_pointer.solver` | `unit.analyses.get(STORAGE_POINTERS)[function]`, or `storage_pointer_result(function)` |
| `SlitherCompilationUnitSolc.parse_top_level_items`, `analyze_contracts`, `parsed`, `analyzed` | `load_source_unit`, `declare_source_units`, `lower_to_slithir`, `build_ssa`, run by `slither.pipeline.SOLIDITY_PIPELINE` |
| `VyperCompilationUnit.analyze_contracts` | `analyze_bodies`, `set_storage_layouts`, `lower_to_slithir`, `build_ssa` (`VYPER_PIPELINE`) |
| `SlitherCore.skip_data_dependency` | removed: nothing is computed unless used |
| `--timing` phases `parse_contracts`, `analyze_contracts`, `convert_to_slithir`, `compute_dependency` | `pass:<name>`, `analysis:<name>`, `detector:<argument>`, `printer:<argument>` |
| `AbstractDetector._detect` is abstract | a detector sets `SCOPE` and a visit method, or implements `_detect` (see CONTRIBUTING.md) |

### SSA has no phi operations

The SSA form is MLIR-style: merges are block parameters and the effects of an operation on
variables it does not name are explicit results (see [SSA](./api/SlithIR-SSA.md)). The `Phi`
and `PhiCallback` operations are removed from `slither.slithir.operations`, and
`node.irs_ssa` holds only the operations. Code that matched on them reads:

| Before | Now |
| --- | --- |
| a `Phi` at the start of a node (a join) | `node.ssa_block_params`; `pred.ssa_jump_args(node)`; or `block_parameters(node)` (`slither.slithir.utils.ssa_form`), whose `.lvalue` is the parameter and `.incoming` the `(predecessor, argument)` pairs |
| a `Phi` in the entry node (`x_1 = phi(x_0, callers' arguments)`, `s_1 = phi(s_0, end versions)`) | the entry block's parameters: a function parameter is its version 0 (`function.parameters_ssa`), a state variable its version at entry; `entry.ssa_entry_args` (or `block_parameters(entry)`, with a `None` predecessor) gives what the callers bind to them |
| a `PhiCallback` after a call or in a modifier's placeholder | the call's `STATE` results: `ir.ssa_results` (`SSAResult`, kind `ResultKind.STATE`), or `ir.state_results` for the versions. `result.previous` is the former `rvalue_no_callback`, `result.sources` the versions the callee (or any function) may leave, `result.operation` the former `callee_ir`. The placeholder is a `Placeholder` operation |
| a `Phi` before a write through a reference (`x_2 = phi(x_1)`) | the store's `WEAK` result (`result.lvalue` is `x_2`, `result.previous` is `x_1`) |
| a `Phi` after a write through a storage pointer (`s_3 = phi(s_2, p_2)`) | the store's `ALIAS` results (`result.previous` is `s_2`, `result.sources` is `[p_2]`) |
| `phi.rvalues`, `phi.read` | `param.read`, `result.read` (the previous version, then the sources) |
| `Function.fix_phi`, `Contract.fix_phi`, `SlitherCompilationUnit.finish_ssa(fix_phi=...)` | `Function.link_ssa`, `Contract.link_ssa`, `slither.pipeline.link_ssa(unit, link=...)` |
| `parameter_entry_versions` (`slither.analyses.dataflow.ssa`) | `parameter_versions`: the entry version of a parameter is always its version 0 |

To walk a node's definitions in execution order, use `ssa_sequence(node)`: its block
parameters, then each operation preceded by its `WEAK` results and followed by its other
results. `ssa_definitions(node)` lists the versions a node defines.

Behaviour changes: parameters are always read at version 0 (no renumbering when a function has
no internal caller); an internal call defines the state variables its callee may write through
further calls too (crytic/slither#434), and no longer defines those it cannot write; a state
variable a function may write is merged at the joins before its exit. `--print slithir-ssa`
prints block parameters with their types, `entry_args` on the entry block, and results after
the lvalue (see [SlithIR text format](./api/SlithIR-text.md#ssa)).

### SSA joins are block arguments

- `Node.phi_origins_local_variables`, `Node.phi_origins_state_variables`,
  `Node.add_phi_origin_local_variable` and `Node.add_phi_origin_state_variable` are removed.
  Use `Node.ssa_block_params` and `Node.ssa_jump_args(successor)`
  (see [SSA](./api/SlithIR-SSA.md)).
- `generate_ssa_irs`, `add_phi_origins`, `fix_phi_rvalues_and_storage_ref`,
  `initiate_all_local_variables_instances`, `last_name` and `update_lvalue` are removed from
  `slither.slithir.utils.ssa`. The construction is `SSABuilder` in
  `slither.slithir.utils.ssa_builder`, run by `Function.generate_slithir_ssa`.
- SSA version numbers can differ from previous releases.

### try/catch control flow

- `NodeType.CATCH` is a deprecated alias of the new `NodeType.CATCH_ERROR`, and its value is
  now `"CATCH_ERROR"` (in `str(node.type)` and in JSON output). The success clause is a
  `NodeType.CATCH_NORMAL` node, and the clauses join at a new `NodeType.ENDTRY` node.
- The `TRY` node holds only the external call, and no longer has an edge that skips the clauses.
  The `returns (...)` variables are defined in the `CATCH_NORMAL` node, and a catch clause
  defines its parameter with a new `Catch` operation.

### SlithIR

Detectors and scripts that match IR patterns may see different operations:

- Implicit conversions are explicit `TypeConversion` operations, and literals take the type
  they are used as.
- `a && b` and `a || b` are control flow when `b` may revert or has side effects, and each
  ternary is split on its own condition.
- The right-hand side of an assignment is evaluated before the left-hand side, and tuple
  assignments read every component before assigning any.
- Negative literals are `int256` constants, and Solidity's literal-only arithmetic is folded to
  constants.
- New operations: `IndexRange` (calldata slices), `Catch`, `Placeholder` (SSA only).
- The constructor arguments a contract gives its bases in the inheritance list
  (`contract B is A(1)`) are `InternalCall`s at the start of its constructor. A contract
  without a constructor that gives such arguments gets an implicit one
  (`Function.is_implicit_constructor`).
- `HighLevelCall.function`, which was a `Function` or a `StateVariable`, is replaced by
  `called_function` (the `Function`, or None), `called_getter` (the public `StateVariable`
  whose getter is called, or None) and `is_resolved`. `LibraryCall.function` is always a
  `Function`.
- `internal_calls` and `all_internal_calls` (of `Node` and `Function`) list only calls to
  functions and modifiers. Calls to builtins such as `require` or `keccak256` are in
  `solidity_calls` and `all_solidity_calls`.
- Call options are recognized from the AST: `f.value(v)` and `f.gas(g)` (before 0.7) only when
  `value`/`gas` is the builtin member of a function value. A user function named `value` or
  `gas` is an ordinary call.
- Literals print as they are written in Solidity: strings quoted, `hex"..."`, and fixed bytes
  as 0x-hex. Function types print with their visibility and mutability.

### Variable types

`Variable.type` is a `Type` or `None`: it no longer holds values that are not `Type` objects,
so `v.type is not None` replaces `isinstance(v.type, Type)`. The replacements print the same
text in SlithIR:

| Before | Now |
| --- | --- |
| a `list[Type]` for a tuple (the lvalue of a call returning several values, a `TupleVariable`) | `TupleType`, whose `elements` are the types: `isinstance(v.type, TupleType)` and `v.type.elements[i]` |
| the `Function` for a reference to a declared function (`this.f`, `C.f`) | `FunctionRefType`, whose `function` is the `Function` |
| `set_type("uint256")`, which made an `ElementaryType` | `set_type(ElementaryType("uint256"))` |

### Data locations

`LocalVariable.location` and `StateVariable.location` are a `DataLocation`
(`slither.core.variables.data_location`): `DEFAULT`, `MEMORY`, `STORAGE`, `CALLDATA`,
`TRANSIENT`, or `REFERENCE_TO_STORAGE` for the SSA placeholder of a storage pointer parameter.
It is a `StrEnum`, so `v.location == "memory"` and `f"{v.location}"` behave as before. Prefer
`v.location is DataLocation.MEMORY`. `set_location("memory")` still works but emits a
`DeprecationWarning`; pass `DataLocation.MEMORY`.

`Function.visibility` and `Variable.visibility` are a `Visibility` (`PUBLIC`, `EXTERNAL`,
`INTERNAL`, `PRIVATE`, `DEFAULT`), and `Contract.contract_kind` a `ContractKind` (`CONTRACT`,
`INTERFACE`, `LIBRARY`), both in `slither.core.declarations.visibility`. They are `StrEnum`s
too: setting a string still works, with a `DeprecationWarning`.

A parameter or return value of a value type (`uint256`, `address`, a contract, an enum, a
function type) has the location `DEFAULT`, as a value type local does: it was `"memory"`. Only a
reference type parameter written without a location (before solc 0.5) is placed in `MEMORY`.

### Solidity parser

The parser reads the typed AST of `slither.solc_parsing.ast` instead of raw JSON. The
`get_key`, `get_children` and `is_compact_ast` methods of the `*Solc` classes and
`MultipleVariablesDeclaration` are removed. `slither.solc_parsing.ast.load.is_compact_ast`
tells the JSON flavors apart.

### Data dependency

The data dependency is context- and field-sensitive by default, so `is_dependent`,
`is_tainted` and `get_dependencies` can return fewer dependencies than before (see
[Data dependency](./api/Data-dependency.md)). `--context-insensitive-data-dependency`, or
`Slither(..., context_insensitive_data_dependency=True)`, restores the previous analysis.

### Reentrancy detectors

`reentrancy-eth`, `reentrancy-no-eth`, `reentrancy-benign`, `reentrancy-events` and
`reentrancy-unlimited-gas` run on the storage-effect analysis of `slither.analyses.reentrancy`
and report at the entry point. Their `find_reentrancies` methods and `FindingKey` /
`FindingValue` types are removed, as are `ReentrancyNoGas.KEY`,
`ReentrancyNoGas.can_callback` and `slither.detectors.reentrancy.reentrancy.to_hashable`. They
derive from `StaleStateReentrancy` and `AfterCallReentrancy`. Locks are proven by analysis, not
recognized by modifier name. Expect different findings, including findings through internal
calls and libraries.

### Other detector changes

`missing-zero-check` uses the value-set analysis: a check counts only when every path to the use
proves the value non-zero, and checks in helpers and modifiers count. `uninitialized-state`,
`constable-states` and `immutable-states` use the writes made through storage parameters at
each call site. `uninitialized-local` no longer counts field writes as reads.
`shadowing-local` and `shadowing-state` don't run on Vyper.

### Typing

Annotations of public APIs are precise (for example, `Node.high_level_calls` is
`list[tuple[Contract, HighLevelCall]]`, which is what it always returned). Code type checked
against Slither may need updates.

`OperationWithLValue` is generic in the type of its lvalue: `Member`, `Index`, `Length` and
`CodeSize` are `OperationWithLValue[ReferenceVariable]`, and only `SolidityCall`,
`InternalCall`, `HighLevelCall` (and `LibraryCall`), `InternalDynamicCall` and `Catch` have an
optional lvalue. Annotate a parameter that takes any operation as `Operation`.

`SolidityType` (`slither.core.solidity_types`) is the closed union of the kinds of `Type`:
`ElementaryType`, `ArrayType`, `MappingType`, `UserDefinedType`, `FunctionType`, `TypeAlias`,
`TypeInformation`, `TupleType` and `FunctionRefType`. `match as_solidity_type(t)` with a final
`case _: assert_never(t)` is checked exhaustive by a type checker. `as_solidity_type` raises for
a `Type` subclass that is none of them, such as one a plugin defines.

## New features

- Detectors: `read-only-reentrancy`, `transaction-order-dependence`, `ecrecover`.
- The `slithir` and `slithir-ssa` printers write the MLIR-like
  [SlithIR text format](./api/SlithIR-text.md), which Slither loads back as a `.slithir` target.
- Vyper 0.4 modules (`initializes`, `uses`, `exports`), the storage layout from the compiler,
  and `@nonreentrant` as a lock.
- A dataflow framework, a value-set analysis, a queryable data-flow graph, shared access paths and
  an interprocedural storage pointer analysis (see [Architecture](./api/Architecture.md)).
- `verify_function_ssa`, an SSA verifier.
- `Operation.lvalue`: None on the operations that write nothing, so reading it needs no
  `isinstance(ir, OperationWithLValue)`.
- `ContractType`, `StructureType` and `EnumType` (in `slither.core.solidity_types`), the
  subclasses of `UserDefinedType` that `UserDefinedType(t)` returns. Their `.type` is the
  `Contract`, `Structure` or `Enum`, so `isinstance(t, ContractType)` does what
  `isinstance(t, UserDefinedType) and isinstance(t.type, Contract)` did. `UserDefinedType`
  checks, equality and hashing are unchanged.
- `Operation.read_variables` (what `read` reads, without constants, Solidity variables,
  contracts, functions and types), `Variable.non_ssa_version` (the variable itself outside SSA)
  and `Variable.is_storage_pointer` (a local variable or parameter in storage, in SSA or not).
- A SlithIR interpreter and its differential fuzzer (see [Interpreter](./api/Interpreter.md)).
- `Variable.is_dynamic`: whether the variable's type has a dynamic size. A constant state
  variable is not dynamic: it is not stored (`bytes constant b = hex"00"`).
- `Contract.using_for_directives`: the contract's own `using ... for ...` directives as
  `UsingForContract` objects, each with its source mapping and what it attaches
  (`directive.using_for`). `Contract.using_for` still merges them with the inherited ones.

## Development

- `make typecheck` runs ty with every rule enabled, and CI requires zero diagnostics.
- The tests use Vyper 0.4.3, and `pyrevm` (in the `test` group, Python < 3.13) for the
  differential tests. Slither has no new runtime dependencies.
