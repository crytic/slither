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
| a `Phi` in the entry node (`x_1 = phi(x_0, callers' arguments)`, `s_1 = phi(s_0, end versions)`) | the entry block's parameters: a function parameter is its version 0 (`function.parameters_ssa`), a state variable its version at entry; `function.ssa_links.entry_args` (or `block_parameters(entry, function.ssa_links)`, with a `None` predecessor) gives what the callers bind to them |
| a `PhiCallback` after a call or in a modifier's placeholder | the call's `STATE` results: `ir.ssa_results` (`SSAResult`, kind `ResultKind.STATE`), or `ir.state_results` for the versions. `result.previous` is the former `rvalue_no_callback`, `function.ssa_links.sources(result)` the versions the callee (or any function) may leave, `result.operation` the former `callee_ir`. The placeholder is a `Placeholder` operation |
| a `Phi` before a write through a reference (`x_2 = phi(x_1)`) | the store's `WEAK` result (`result.lvalue` is `x_2`, `result.previous` is `x_1`) |
| a `Phi` after a write through a storage pointer (`s_3 = phi(s_2, p_2)`) | the store's `ALIAS` results (`result.previous` is `s_2`, `result.sources` is `[p_2]`) |
| `phi.rvalues`, `phi.read` | `param.read`, `function.ssa_links.read(result)` (the previous version, then the sources) |
| `Function.fix_phi`, `Contract.fix_phi`, `SlitherCompilationUnit.finish_ssa(fix_phi=...)` | `Function.link_ssa`, `Contract.link_ssa`, `slither.pipeline.link_ssa(unit, link=...)` |
| `parameter_entry_versions` (`slither.analyses.dataflow.ssa`) | `parameter_versions`: the entry version of a parameter is always its version 0 |

To walk a node's definitions in execution order, use `ssa_sequence(node, function.ssa_links)`: its block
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

### Calls of a binding

A function body declared in a contract runs in every contract inheriting it, and what its
calls reach depends on that contract. The functions and modifiers a contract lists are its
bindings: `binding.function` is the declaration and `binding.contract` the contract it is
reached in. The calls of a binding are `binding.calls`, `binding.calls_at(node)` and, through
internal and library calls and modifiers, `binding.all_calls()` (`Contract.all_calls()` for
every function and modifier of a contract). Each is a `Call`
(`slither.core.declarations.binding`) with its `operation`, `node`, `caller`, `kind`
(`CallKind`), `target` and `target_contract`:

| Kind | Operation | `target` |
| --- | --- | --- |
| `INTERNAL` | `InternalCall` | the binding called (the override the contract reaches) |
| `EXTERNAL` | `HighLevelCall`, `this.f()` included | the function called, or the `StateVariable` whose getter is called |
| `LIBRARY` | `LibraryCall` | the library function |
| `DELEGATE` | `LowLevelCall` (`delegatecall`, `callcode`) | None |
| `LOW_LEVEL` | `LowLevelCall` (`call`, `staticcall`) | None |
| `BUILTIN` | `SolidityCall` | the `SolidityFunction` |
| `DYNAMIC` | `InternalDynamicCall` | None |

`call.inline_callee` is the function an internal or library call runs on the caller's storage
(`inline_callee(caller, ir)` for an operation, SSA or not); it replaces
`storage_callee` (`slither.analyses.storage_pointer.results`), which is removed.

| Before | Now |
| --- | --- |
| `function.high_level_calls`, `node.high_level_calls` (deprecated) | `[c for c in function.calls if c.is_high_level]` (`function.calls_at(node)`); the contract is `c.target_contract` |
| `function.all_high_level_calls()`, `contract.all_high_level_calls` (deprecated) | `function.all_calls()`, `contract.all_calls()`, filtered the same way |
| `HighLevelCall.destination_contract` (deprecated) | `Call.target_contract`, which takes `this` from the binding, not from `node.function` |
| `ir.called_function if isinstance(ir, HighLevelCall) else ir.function` | `call.target` |
| `slither.core.declarations.dispatch.resolve` (now private) | `call.target` |
| `statement.modifier` of `function.modifiers_statements` | `function.modifier_of(statement)`: the modifier the binding runs there (`function.modifiers` lists them) |
| `operations_in_loops(contract, is_match)` with `is_match(ir)` (`slither.utils.loops`) | `is_match(binding, ir)`: the binding running ir |

The deprecated forms keep their tuple results and raise a `DeprecationWarning`.
`function.internal_calls` and `function.library_calls` are views over `calls`: they list the
operations in node and IR order, without duplicates as before.

### One body per declaration

An inherited function or modifier is no longer a copy with its own nodes and IR. It is parsed,
lowered to SlithIR and put in SSA form once, as its declaration. The function a contract
lists for an inherited declaration is a binding (`slither.core.declarations.bound`). It shares
the declaration's nodes, variables, IR and SSA, and keeps what depends on the contract: its
`contract`, its `calls` and `all_*` results, its `ssa_links`, `context`, `overrides`,
`overridden_by`, `is_shadowed`, `shadows` and `reachable_from_functions`.
`function.has_own_body` is False for a binding.

| Before | Now |
| --- | --- |
| `node.function` is the copy the node belongs to | `node.function` is the declaration. Keep the binding you iterate (`contract.functions`) and pass it along |
| `node.function.contract` is the inheriting contract | it is the declaring contract; take the contract from the binding |
| `ir.function`, `ir.called_function` are resolved in the inheriting contract | they are resolved in the declaring contract; `call.target` gives what the binding reaches, including the getter of a public state variable that overrides the function `this.f()` names |
| each copy has its own SSA, numbered per contract | each declaration has one SSA. The versions of a state variable are numbered across the compilation unit. A call defines the state variables that the callee of any binding may write, those of derived contracts included. `binding.ssa_links` holds what differs per binding (entry arguments, the sources of state results, storage pointer targets) |
| `node.context`, and per-node state in your analyses, is per copy | it is shared by the bindings of a body: key it by `(binding, node)` |
| `contract.convert_expression_to_slithir_ssa()` | `slither.slithir.utils.ssa.add_ssa_ir_to_contracts(contracts)`, which builds the SSA of the whole unit |
| `function.add_reachable_from_node(node, ir)` | `function.add_reachable_from_node(node, ir, caller)`, where caller is the calling binding |
| `copy_differences` (`slither.slithir.utils.dispatch_check`) | removed: there are no copies to compare |

`compilation_unit.functions` and `compilation_unit.modifiers` still list every binding. To
process each body once, use `contract.functions_and_modifiers_with_body`. In the IR text
frontend that list also includes the inherited copies it reads.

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
- Negative literals are `int256` constants, and Solidity's literal-only arithmetic (shifts
  included) is folded to constants, with solc's rational semantics.
- `keccak256` of a string or hex literal is a `bytes32` constant, not a `SolidityCall`: its
  `original_value` is the call (`keccak256("x")`), and `Constant.hash_preimage` is the literal
  hashed (crytic/slither#1512).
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

`SlitherCompilationUnitSolc` is renamed `SolidityCompilationUnit`, after its Vyper counterpart
`VyperCompilationUnit`. The module (`slither.solc_parsing.slither_compilation_unit_solc`) is
unchanged. Importing the old name still works but raises a `DeprecationWarning`, and it will be
removed in a later release.

### Result filtering

Detector results go through one filtering stage, `slither.result_filter`
(`slither.core.filtering.ResultFilter`), whose `drop_reason(result)` says why a result is
dropped. `valid_result`, `has_ignore_comment`, `add_path_to_filter`, `add_path_to_include` and
`get_unused_ignore_comments` still work and use it. Two behaviors changed:

- A trailing `/` of a `--filter-paths` or `--include-paths` expression is kept: `test/` no
  longer matches `test_utils/A.sol` or `/home/me/test_project/src/A.sol`. Only the leading
  `./`, `../` and `/` are stripped.
- An incorrect regular expression raises a `SlitherError` naming it when Slither starts,
  instead of logging an error for every result and being ignored.
- `slither.db.json` entries are `{id, check, description, triage_key}`: no elements, no
  absolute paths. A result is hidden when its id or its `triage_key` (detector, and the type,
  name, parent and relative file of its elements) matches one; older databases are read as
  before and rewritten in the new form.
- `--warn-unused-ignores` no longer lists comments in files the path filters drop, and a comment
  that suppressed a path-filtered result counts as used.
- `slither-disable` comments can be block comments (`/* ... */`).
- `--detect a,b` runs the detectors by impact, like the default (crytic/slither#2497).
- `--diff REF` (`diff=` in Python) keeps only the results on lines changed since `REF`.
- `unused-import` results have the unused directives as elements (type `import`), so path
  filters and `slither-disable` comments apply to them; they had no elements before, and no
  filter dropped them. Their descriptions and ids are unchanged.

The private attributes `_paths_to_filter`, `_paths_to_include`, `_exclude_dependencies`,
`_ignore_ranges`, `_all_ignore_comments`, `_used_ignore_comments` and
`_previous_results_ids` are gone; their data is in `slither.result_filter`.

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
calls and libraries. Calls made from inline assembly are external calls too: `call` and
`callcode` (sending ether unless the value is zero) and `delegatecall` can reenter; `staticcall`
cannot change state, like a view call.

The reentrancy detectors trust addresses no attacker can set: a call to an immutable or
constant address, or to a variable set only in the constructor or only by owner-guarded
setters, is no reentrancy point, whether it changes state or not, also once passed to a
library such as SafeERC20 (a contract the codebase
creates there is analyzed from its code). Such a callee that calls back anyway, like a token
with transfer hooks, is then not reported. `--reentrancy-untrusted-fixed-callees`, or
`Slither(..., reentrancy_untrusted_fixed_callees=True)`, trusts only their view calls.

### Other detector changes

`missing-zero-check` uses the value-set analysis: a check counts only when every path to the use
proves the value non-zero, and checks in helpers and modifiers count. `uninitialized-state`,
`constable-states` and `immutable-states` use the writes made through storage parameters at
each call site. `uninitialized-local` no longer counts field writes as reads.
`shadowing-local` and `shadowing-state` don't run on Vyper.

`calls-loop`, `costly-loop`, `delegatecall-loop` and `msg-value-loop` replace the "Calls stack
containing the loop" lines of a finding reached through internal calls with its call path from
the entry point: the loop's condition, then each call site, as `loop:` and `call:` steps in the
format of the taint flows. The JSON has it in `additional_fields.call_path` (`source`, the entry
point; `steps`, node elements with a `flow_kind`; `sink`), built with
`slither.utils.call_path.CallPath`. Their result ids change with the descriptions.

The `backdoor` example detector is no longer registered by default, so `--detect backdoor`
fails. It stays in `slither.detectors.examples.backdoor` as an example: register it with
`Slither.register_detector`.

### Printers

- A contract without a constructor that gives its bases constructor arguments
  (`contract B is A(1) {}`) has an implicit constructor (see [SlithIR](#slithir)). The
  `constructor-calls` printer lists it with the arguments as its text, and the `constructors` of
  the `echidna` printer give `B`'s `constructor()` instead of `A`'s.
- Every `?:`, and each `&&` or `||` whose right operand may revert or has side effects, is
  control flow (see [SlithIR](#slithir)), so the cyclomatic complexity of functions using them
  is higher. `human-summary` flags more contracts
  as complex code, and the complexity of `function-summary` changes.

- `--printer-filter REGEX` keeps the table rows of the printers with a cell matching REGEX, and
  `--printer-sort` sorts them (`Slither(printer_filter=..., printer_sort=...)`), in the text and
  the JSON output alike. `modifiers`, `require` and `vars-and-auth` no longer list the functions
  initializing state variables (`slitherConstructorVariables`).

### Expressions

The expression tree on nodes and variables moved from `slither.core.expressions` to `slither.hir`
(a typed high-level IR, built by the Solidity, Yul and Vyper parsers). It is the input of the IR
lowering. `slither.core.expressions` and its submodules still import, and are the same modules
as `slither.hir` and its submodules (`slither.core.expressions.literal.Literal` is
`slither.hir.literal.Literal`); import `slither.hir` in new code. Inside Slither, only the
parsers, the lowering, the pre-IR constant evaluation and three syntax detectors import it
(`tests/unit/hir/test_import_freeze.py`).

Read the IR for facts about the code. Each operation now carries what used to be taken from its
expression:

| Before | Now |
| --- | --- |
| `ir.expression.source_mapping` | `ir.source` |
| `str(ir.expression)` | `ir.source_text` |
| `ir.expression` is a `pop()` or `push()` call, `type(C).creationCode`, `x++`, `-x` | `ir.origin` (`slither.slithir.operations.Origin`) |
| `ir.expression.common_type` | `Binary.common_type` |
| `ir.expression.type` of `a += b` | `Binary.assignment_operator` (`"+="`) |
| `ConstantFolding(variable.expression, t).result()` | `slither.analyses.constant_value.fold_initializer(variable, t)`; `slither.visitors.expression.constant_evaluation.evaluate(expression)` for an expression |
| `isinstance(variable.expression, Literal)` | `variable.initializer_is_literal`, `literal_initializer(variable)` |
| `ExportValues(state_variable.expression)` | the operations of `state_variable.initializer_irs` |
| `slither.analyses.storage_pointer.propagation.folded_constant` | `slither.analyses.constant_value.folded_constant` |

`slither.visitors.expression.expression_printer.ExpressionPrinter`, which nothing used, is
removed.

The expression classes keep their data in typed `__slots__` fields instead of private attributes
behind properties (`literal.value`, `identifier.value`, `member_access.expression` read as
before, and can be assigned). The fields that changed:

| Before | Now |
| --- | --- |
| `expression.set_lvalue()` | `expression.is_lvalue = True` |
| `identifier.expression` (the identifier itself) | `identifier` |
| `expressions` of `BinaryOperation`, `AssignmentOperation` and `IndexAccess` | `expression_left`, `expression_right` |
| `conditional.expressions` | `if_expression`, `then_expression`, `else_expression` |
| `call.call_value`, `call.call_gas`, `call.call_salt` | `call.options.value`, `.gas`, `.salt` (`CallOptions`) |
| `call.member_options` (`.value(v).gas(g)`) | `call.options.members` |
| `call.skip_contract_check`, `default_return_value`, `max_outsize`, `revert_on_failure` | the same fields of `VyperCall`, the `CallExpression` of the Vyper calls that take them |
| `NewContract.call_value`, `NewContract.call_salt` (never set) | removed: the options are on the call |
| `BinaryOperation.type`, `UnaryOperation.type`, `AssignmentOperation.type` (the operator) | `.operator` (`BinaryOperationType`, `UnaryOperationType`, `AssignmentOperationType`); `.type` is the type of the result: solc's `typeString`, Vyper's annotation, `None` when unknown (Yul, and the assignments of initial values that Slither builds). `AssignmentOperation.expression_return_type` is unchanged |

`slither-read-storage` finds the type stored in an unstructured storage slot from the IR: the
`sload`/`sstore` builtins and the StorageSlot getters called with the slot, and locals whose
initial value folds to the slot (before, only locals initialized with the same text counted).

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

## Deprecations

These still work and emit a `DeprecationWarning`. They are computed from the expression of a
node when first read:

| Deprecated | Use |
| --- | --- |
| `Node.variables_read_as_expression`, `Function.variables_read_as_expression` | `variables_read` |
| `Node.variables_written_as_expression`, `Function.variables_written_as_expression` | `variables_written` |
| `Node.calls_as_expression`, `Function.calls_as_expressions` | the call operations of `irs` |
| `Node.internal_calls_as_expressions` | `internal_calls`, `solidity_calls`, `library_calls` |
| `Node.external_calls_as_expressions`, `Function.external_calls_as_expressions` | `high_level_calls`, `low_level_calls` |

## New features

- solc JSON targets: standard JSON input, standard JSON output, combined JSON and build-info files
  (see [Usage](./Usage.md#solc-json)).
- Detectors: `read-only-reentrancy`, `transaction-order-dependence`, `ecrecover`,
  `ecrecover-malleable`, `memory-safe-comment`.
- The `slithir` and `slithir-ssa` printers write the MLIR-like
  [SlithIR text format](./api/SlithIR-text.md), which Slither loads back as a `.slithir` target.
- Vyper 0.4 modules (`initializes`, `uses`, `exports`), the storage layout from the compiler,
  and `@nonreentrant` as a lock.
- `natspec` on contracts, functions, modifiers, events, errors and state variables: the tags of
  their NatSpec comment (`slither.core.declarations.natspec.NatSpec`: notice, dev, params,
  returns, custom tags, ...), None without comment.
- A dataflow framework, a value-set analysis, a queryable data-flow graph, shared access paths and
  an interprocedural storage pointer analysis (see [Architecture](./api/Architecture.md)).
- `verify_function_ssa`, an SSA verifier.
- `returns_source(binding, source)` and `returned_values(binding)`
  (`slither.analyses.returned_values`): the return values of a function that are `msg.sender`,
  `tx.origin` or a parameter, through copies and internal calls such as `_msgSender()` (see
  [Data dependency](./api/Data-dependency.md#returned-values)).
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
