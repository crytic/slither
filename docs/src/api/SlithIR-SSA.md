# SSA

Slither has a Static Single Assignment (SSA) form of SlithIR, `node.irs_ssa`. Every variable is
assigned once: each definition of a local or state variable creates a new version (`x_1`,
`x_2`, ...), and `.non_ssa_version` gives back the original variable. SSA is what the data
dependency and the other dataflow analyses run on.

The SSA has no phi operations. As in MLIR, merges are block arguments and the effects of an
operation on variables it does not name are explicit results. The [SSA
printer](../printers/Printer-documentation.md#slithir-ssa) shows this representation (see
[SlithIR text format](SlithIR-text.md#ssa)).

## Block parameters

A node where several definitions of a variable meet declares a block parameter for it,
`node.ssa_block_params`, defined when the node is entered. Each predecessor passes one argument
per parameter on its edge, `pred.ssa_jump_args(node)`, in the same order:

```solidity
function add(uint256 n) public returns (uint256) {
    if (n > 10) { n = 10; }  // the IF node passes n_0, the assignment passes n_1
    count += n;              // END_IF declares the block parameter n_2
    return count;
}
```

`slither.slithir.utils.ssa_form.block_parameters(node)` pairs each parameter with the
`(predecessor, argument)` pairs it receives:

```python
from slither.slithir.utils.ssa_form import block_parameters

for node in function.nodes:
    for param in block_parameters(node, function.ssa_links):
        print(param.lvalue, [(str(pred), str(arg)) for pred, arg in param.incoming])
```

Analyses on the dataflow framework bind the arguments on each edge with
`slither.analyses.dataflow.ssa.edge_bindings`, so a value refined on one branch reaches the join
refined.

### The entry block

The parameters of the entry node are the function's parameters, always at version 0, and the
state variables the function reads before writing them. They receive their values from outside
the function. What they receive depends on the contract the function is reached in, so it is
not part of the IR but of the function's links, `function.ssa_links`
(`slither.slithir.utils.ssa_form.SSALinks`): `links.entry_args` has one list per entry
parameter, which `block_parameters(entry, links)` gives with a `None` predecessor
(`param.is_entry`):

- a parameter receives the arguments of the internal call sites (constants left out; a function
  callable from outside also receives arguments the IR cannot see);
- a state variable receives its initial version and its versions at the end of every function
  of the contract: a transaction starts from the state any transaction may have left.

Every version a function reads is defined in it: by an operation, an operation's result, a
block parameter or an entry parameter. Version 0 of a local that is not a parameter is its zero
value (at entry, and again at a declaration without value).

## Operation results

An operation that changes a variable without naming it as its lvalue defines the new version as
a result, `ir.ssa_results` (`slither.slithir.operations.SSAResult`). A result has a `kind`
(`ResultKind`), the version it defines (`lvalue`), the version before the operation
(`previous`) and the other values it may take: `links.sources(result)`, with `links` the
function's `ssa_links`. `links.read(result)` is `[previous, *sources]`. The sources of a `STATE`
result depend on the contract the function is reached in and are only in the links;
`result.sources` holds the sources the declaration fixes (the pointer of an `ALIAS` result).

- `WEAK`: the variable written through a reference (`x[i] = v` defines a new version of `x`).
  It is defined just before the operation, holding the previous value, and the operation writes
  into it.
- `ALIAS`: what a storage pointer written through may point to (`p.f = v` defines new versions
  of the state variables `p` may alias). Its source is the pointer.
- `STATE`: a state variable a call may change; `ir.state_results` lists them. Its sources are
  the versions the variable may have where the callee ends.

Which state variables a call defines:

- an internal call: those its callee may write, directly or through its own internal calls (a
  fixpoint over the contract's internal call graph, which covers recursion), and every state
  variable if the callee may make a call that may run anything; the sources are the callee's
  versions at its end. In `f() { g(); }`, `g() { e(); }`, `e() { a -= 1; }`, g's call
  to e defines `a` from e's end version, and f's call to g merges g's end version, which is
  that result. An internal call to a function outside the contract (a library's internal
  function, a free function) defines every state variable;
- an external, low-level or dynamic call, and assembly `sstore`, `tstore`, `call`, `callcode`,
  `delegatecall`, `create`, `create2`: every state variable but the constants (and the
  immutables outside a constructor or modifier), as the call may reenter any function; the
  sources are the versions at the end of every function of the contract;
- the `_` of a modifier, a `Placeholder` operation in `node.irs_ssa`: every state variable, as
  the modified function's body runs there;
- a library call: none.

Results are pruned like block parameters: a call defines a state variable only where it is
still read, or where the function may end with it written (directly or through its internal
calls).

On the exceptional edges of a try statement (from `TRY` to its `CATCH_ERROR` clauses), the
tried call has no effect: the clauses see the versions from before the call.

`slither.slithir.utils.ssa_form.ssa_sequence(node, links)` lists a node's definitions and operations
in execution order: its block parameters, then each operation preceded by its `WEAK` results
and followed by its other results. `ssa_definitions(node)` lists the versions it defines.

```python
from slither.slithir.operations import ResultKind
from slither.slithir.utils.ssa_form import BlockParameter, SSAResult, ssa_sequence

links = function.ssa_links
for node in function.nodes:
    for step in ssa_sequence(node, links):
        if isinstance(step, BlockParameter):
            ...  # step.lvalue merges step.read
        elif isinstance(step, SSAResult) and step.kind is ResultKind.STATE:
            ...  # step.operation may change step.lvalue, from links.read(step)
        elif isinstance(step, SSAResult):
            ...  # a weak or alias update
        else:
            ...  # an operation
```

The values from other functions (entry arguments, the sources of state results) are bound by
`Function.link_ssa` once every function of the compilation unit has its SSA.

## Definitions and uses

Every SSA value has exactly one definition in its function: an operation (its lvalue), a block
parameter (a merge, or at the entry node the value received from outside), or an operation's
result. A reference variable is defined by the operation creating it (an index, a member
access, a length); an assignment through it writes where it points, and counts as a use of the
reference. `Function` answers both directions from an index built the first time it is asked
(`slither/analyses/dataflow/def_use.py`):

- `function.ssa_definition(value)`: the step defining an SSA value, or `None` for a value the
  function does not define (a constant, a non-SSA variable);
- `function.ssa_uses(value)`: the operations, block parameters and results reading it, in
  execution order;
- `function.ssa_definitions(variable)`: for a non-SSA variable, the operations and results
  writing any of its versions (block parameters, which only merge or receive versions, left
  out); for an SSA value, its definition.

Which operations produced this value:

```python
from slither.slithir.operations import Return
from slither.slithir.utils.ssa_form import BlockParameter

def producers(function, value, seen=None):
    """The operations whose results flow into value, through copies and merges."""
    seen = set() if seen is None else seen
    if value in seen:
        return []
    seen.add(value)
    step = function.ssa_definition(value)
    if step is None or (isinstance(step, BlockParameter) and step.is_entry):
        return []  # a constant, a parameter or the state at entry
    if isinstance(step, BlockParameter):
        return [op for incoming in step.read for op in producers(function, incoming, seen)]
    return [step]

for node in function.nodes:
    for ir in node.irs_ssa:
        if isinstance(ir, Return):
            for value in ir.values:
                print(value, "<-", [str(op) for op in producers(function, value)])
```

Where this value is used:

```python
amount = function.parameters[0]
entry = next(v for v in function.parameters_ssa if v.non_ssa_version is amount)
for step in function.ssa_uses(entry):
    print(step.node.source_text, "uses", entry, "in", step)
```

The cross-function view, data flowing into callees, back from returns and through storage, is
the data flow graph (`slither.analyses.dataflow.flow_graph.data_flow_graph(compilation_unit)`):
`graph.incoming(value)` lists the edges into a value, `graph.definitions(variable)` the
definitions in every function, and `graph.explain(sink, source)` a shortest chain of edges from
a source to a sink. Detector findings that rest on a dependency print such a chain under the
finding (see [JSON output](JSON-output.md)).

## Verifier

`verify_function_ssa(function)` (`slither/slithir/utils/ssa_verifier.py`) returns the
violations of the SSA invariants found in a function, and an empty list when it is well formed:
one definition per version, every version read defined (block parameters and results included)
and its definition dominating the use, every use reading the version that reaches it, block
arguments matching the versions at the end of each predecessor, and locals belonging to their
function. It also checks the merges against classic reaching definitions computed on the
non-SSA IR (`slither/slithir/utils/ssa_reaching.py`): at every use, the version must stand for
exactly the definitions that reach it.

```python
from slither.slithir.utils.ssa_verifier import verify_function_ssa

for function in compilation_unit.functions_and_modifiers:
    for violation in verify_function_ssa(function):
        print(violation)  # [kind] function @ node: message
```
