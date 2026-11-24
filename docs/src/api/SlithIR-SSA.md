# SSA

Slither has a Static Single Assignment (SSA) form of SlithIR, `node.irs_ssa`. Every variable is
assigned once: each assignment of a local or state variable creates a new version (`x_1`,
`x_2`, ...), and `.non_ssa_version` gives back the original variable. Version 0 is the value at
function entry (a parameter, the zero value of a local, the storage of a state variable). SSA is
what the data dependency and the other dataflow analyses run on.

The [SSA printer](../printers/Printer-documentation.md#slithir-ssa) shows this representation.

## Block arguments

Joins are block arguments. A node where several definitions of a variable meet declares a block
parameter for it, `node.ssa_block_params`, defined when the node is entered. Each predecessor
passes one argument per parameter on its edge, `pred.ssa_jump_args(node)`, in the same order:

```solidity
function add(uint256 n) public returns (uint256) {
    if (n > 10) { n = 10; }  // the IF node passes n_0, the assignment passes n_1
    count += n;              // END_IF declares the block parameter n_2
    return count;
}
```

```python
for node in function.nodes:
    for pred in node.fathers:
        args = pred.ssa_jump_args(node)  # None when node has no block parameters
        print(node, list(zip(node.ssa_block_params, args or [])))
```

Parameters are placed on the iterated dominance frontier of the definitions of each variable
(pruned by liveness for locals), then variables are renamed along the dominator tree (Cytron et
al.; `slither/slithir/utils/ssa_builder.py`). Writes through a reference (`x[i] = v`,
`s.f = v`) are weak updates of the variable the reference points to.

The `BlockArgumentPhi` operations at the start of `node.irs_ssa` restate the block parameters
as phis, for analyses written against phi nodes. They are a read-only view: change
`ssa_block_params` and `ssa_jump_args` instead. Analyses on the dataflow framework bind the
arguments on each edge with `slither.analyses.dataflow.ssa.edge_bindings`, so a value refined on
one branch reaches the join refined.

The remaining `Phi` operations are not control-flow joins: the entry phis of parameters and
state variables merge the values the callers pass, and `PhiCallback` gives a state variable a
new version after a call that may change it.

On the exceptional edges of a try statement (from `TRY` to its `CATCH_ERROR` clauses), the
tried call has no effect: the clauses see the versions from before the call.

## Verifier

`verify_function_ssa(function)` (`slither/slithir/utils/ssa_verifier.py`) returns the
violations of the SSA invariants found in a function, and an empty list when it is well formed:
one definition per version, every use dominated by its definition and reading the version that
reaches it, block arguments matching the versions at the end of each predecessor, and locals
belonging to their function.

```python
from slither.slithir.utils.ssa_verifier import verify_function_ssa

for function in compilation_unit.functions_and_modifiers:
    for violation in verify_function_ssa(function):
        print(violation)  # [kind] function @ node: message
```
