# Architecture

Slither runs in stages, and each stage reads only the output of the stage before it:

```
Solidity source --solc--> JSON AST (compact or legacy) --> typed solc AST --+
Vyper source --vyper >= 0.4--> annotated AST + storage layout --------------+
                                                                            |
                                                                            v
              core model: contracts, functions, CFG nodes, expressions
                                                                            |  lowering (slither/slithir/convert.py)
                                                                            v
  SlithIR text (.slithir) ----------------------------------------> SlithIR (node.irs)
                                                                            |  SSA construction
                                                                            v
              SSA with block arguments (node.irs_ssa)
                                                                            |  SlitherCompilationUnit.finish_ssa
                                                                            v
  analyses: storage pointers, data dependency, value sets, reentrancy effects
                                                                            |
                                                                            v
              detectors, printers, tools, Python API
```

## Frontends

- **Solidity** (`slither/solc_parsing`). crytic-compile runs solc. `slither.solc_parsing.ast`
  converts both JSON flavors (compact, solc >= 0.4.12, and legacy, solc < 0.8) into one set of
  dataclasses (`slither/solc_parsing/ast/nodes.py`). The parser builds the core model from these
  dataclasses only and never reads raw JSON, so it doesn't need to know which flavor solc emitted.
  Names are resolved once, before any declaration is analyzed (`slither/solc_parsing/resolution`):
  a scope graph of the source units (import edges, contract scopes over solc's linearization,
  function and block scopes) binds every identifier, type name and module member to the AST id
  of its declaration, keeping solc's `referencedDeclaration` and computing it where legacy ASTs
  of solc < 0.4.12 omit it. The parser then maps ids to core objects; virtual dispatch and
  `super` are a separate rebinding in the contract an inherited body is analyzed in. The tests
  under `tests/unit/solc_parsing/resolution` use solc as the oracle, on tests of solc's own suite
  and on the ASTs of the parsing tests for every solc version.
- **Vyper** (`slither/vyper_parsing`). Requires Vyper >= 0.4.0. The frontend reads the
  compiler's annotated (typed) AST of the target and of every module it imports, plus the storage
  layout the compiler reports (`vyper -f layout`). Each module and interface becomes a
  `Contract`. A module that imports other modules includes their code the way a Solidity
  contract includes its bases. `@nonreentrant` is modelled as a lock. When the installed
  crytic-compile supports Vyper modules (it defines `VYPER_MODULES_MIN_VERSION`), Slither
  compiles through it; otherwise `slither/vyper_parsing/compilation.py` runs the compiler itself.
- **SlithIR text** (`slither/slithir/text`). A `.slithir` file enters the pipeline at the
  SlithIR stage, with no compiler involved. See [SlithIR text format](./SlithIR-text.md).

## SlithIR

Each frontend lowers expressions to SlithIR (see [SlithIR](./SlithIR.md)). The IR spells out
several things the source leaves implicit:

- Solidity's implicit conversions become `TypeConversion` operations
  (`slither/slithir/utils/implicit_conversion.py`), so every operation reads values of the type
  it expects. Binary operations use the common type solc reports.
- `a && b` and `a || b` become control flow when the right operand may revert or has side
  effects. Ternaries are split into control flow, one condition at a time.
- Evaluation order follows solc: the right-hand side of an assignment runs before the
  left-hand side, and tuple components are read before any of them is assigned.
- try/catch: the `TRY` node holds only the external call. Its sons are a `CATCH_NORMAL` node
  (the success clause) and one `CATCH_ERROR` node per catch clause, all joining at `ENDTRY`.
  A catch clause defines its parameter with a `Catch` operation.
- Base constructor arguments, calldata slices (`IndexRange`) and anonymous events are
  explicit, and Solidity's literal-only arithmetic is folded to constants.

## SSA

`slither/slithir/utils/ssa_builder.py` builds the SSA form with basic-block arguments,
following Cytron et al. A node where several definitions meet declares block parameters, and each
predecessor passes one argument per parameter on its edge; the entry block's parameters are the
function's parameters and the state it reads. An operation defines the variables it changes
without naming them (a write through a reference, a call) as explicit results. There are no phi
operations. `verify_function_ssa`
(`slither/slithir/utils/ssa_verifier.py`) checks that the result is well formed, and the
end-to-end test corpora are checked with it. See [SSA](./SlithIR-SSA.md).

Once every function has its SSA, `SlitherCompilationUnit.finish_ssa`, which all frontends
share, propagates internal calls, binds the entry parameters and the state results of calls to
the other functions' values (`Function.link_ssa`), computes the
read/write sets and runs the storage pointer analysis.

## Analyses

- **Dataflow framework** (`slither/analyses/dataflow`). The parts are separate modules: a
  lattice protocol (`lattice`), the control-flow view of a function (`graph`, forward or
  backward), weak topological ordering (`wto`), intraprocedural solvers (`engine.solve`, with
  widening at loop heads) and on-demand interprocedural summaries with bounded call strings
  (`interproc.SummaryEngine`, which also handles recursion). `ssa.edge_bindings` binds block
  arguments while an analysis follows an edge, so a value refined on one branch reaches the join
  refined. Clients:
  - `dependency`: the context- and field-sensitive data dependency
    (see [Data dependency](./Data-dependency.md));
  - `value_analysis`: an interprocedural value-set analysis (constants, intervals, nullness),
    used by `missing-zero-check`;
  - `flow_graph`: data flow kept as a graph that can be queried (`definitions`, `explain`).
- **Access paths** (`slither/analyses/access_path.py`). One representation of storage and
  memory locations (`C.s.balances[msg.sender].amount`), shared by the data dependency, the
  reentrancy analysis and the storage pointer analysis.
- **Storage pointers** (`slither/analyses/storage_pointer`). An interprocedural analysis of
  what storage locals and storage parameters point to. It merges the state variables reached
  through pointers into the read/write sets, so `p.a = 1` with `S storage p = s` counts as a
  write of `s`, and it gives callers the writes of each call site.
- **Reentrancy** (`slither/analyses/reentrancy`). A compositional storage-effect analysis that
  runs on the shared summary engine. For every external call site it computes the stale writes,
  the entry points that can be reentered, and the locks proven to hold. Locks are found by
  analysis, not by modifier name. The `reentrancy-*`, `read-only-reentrancy` and
  `transaction-order-dependence` detectors report its results.

## Interpreter

`slither/slithir/interpreter` executes SlithIR, either the IR or the SSA form, with
EVM-faithful storage, ABI encoding, logs and revert data. Its differential fuzzer compares the
interpreter with the compiled bytecode run in revm, which tests the lowering end to end. See
[Interpreter](./Interpreter.md).

## Typing

The package and the tests are type checked with [ty](https://github.com/astral-sh/ty) using every
rule (`[tool.ty]` in `pyproject.toml`, `make typecheck`). Only rule-specific
`# ty: ignore[rule]` comments suppress a diagnostic, and CI requires zero diagnostics.
