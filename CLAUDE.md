# Slither

Static analyzer for Solidity and Vyper (>= 0.4) smart contracts. Detects vulnerabilities, prints contract information, and provides an intermediate representation (SlithIR) for analysis.

## Architecture

```
slither/
├── analyses/       # Dataflow framework, data dependency, access paths, storage pointers, reentrancy
├── core/           # Core classes: SlitherCore, Contract, Function, Node
├── detectors/      # Security checks (subclass AbstractDetector)
├── hir/            # Frontend expression tree, lowered to SlithIR; only producers and lowering import it
├── printers/       # Output formatters (subclass AbstractPrinter)
├── slithir/        # IR: lowering (convert.py), SSA (utils/ssa_builder.py), text format, interpreter
├── solc_parsing/   # Solidity frontend; ast/ holds the typed AST of both solc JSON flavors
├── vyper_parsing/  # Vyper >= 0.4 frontend (annotated AST, modules)
└── tools/          # CLI tools (slither-read-storage, slither-mutate, etc.)
```

Stages: compiler AST -> core model and expression tree (`slither.hir`) -> SlithIR -> SSA with block arguments -> analyses -> detectors.
See [docs/src/api/Architecture.md](docs/src/api/Architecture.md) for the stages and
[CONTRIBUTING.md](CONTRIBUTING.md) for how to add detectors.

## Development

| tool    | purpose       |
|---------|---------------|
| `uv`    | deps & venv   |
| `ruff`  | lint & format |
| `ty`    | type checking (every rule; 0 diagnostics) |
| `prek`  | pre-commit hooks |
| `pytest`| tests         |

```bash
make dev                    # Setup dev environment + pre-commit hooks
make lint                   # Run ruff check
make reformat               # Run ruff format
make typecheck              # Run ty (must report 0 diagnostics)
make test                   # Run all tests
pytest tests/unit/ -q       # Fast unit tests only
```

### Navigating the codebase

Use `rg` for text search and `ast-grep` for structural patterns:

```bash
# Find class definition
ast-grep --pattern 'class Contract($_): $$$' --lang py slither

# Find all detector implementations
ast-grep --pattern 'class $NAME(AbstractDetector): $$$' --lang py slither/detectors

# Find method usages
rg "\.is_interface" slither

# Find function signatures
ast-grep --pattern 'def _detect($$$)' --lang py slither/detectors

# Trace imports
rg "^from slither\.core" slither
```

## Code Standards

### Philosophy
- **No speculative features** - Don't add "might be useful" functionality
- **No premature abstraction** - Don't create utilities until you've written the same code three times
- **Clarity over cleverness** - Prefer explicit, readable code over dense one-liners
- **Justify new dependencies** - Each dependency is maintenance burden and complexity
- **Structured output first** - New commands must support `--json`. Human-readable is secondary.
- **Atomic operations** - Don't bundle decision logic; separate analyze → suggest → apply for composability.

### Code quality
- **Comments** - Code should be self-documenting. No commented-out code (delete it). No comments that repeat what code does.
- **Errors** - Fail fast with clear, actionable messages. Include context: what failed, which file/contract, suggested fix. Never swallow exceptions.
- **When uncertain** - State your assumption and proceed for small decisions. Ask before changes with significant consequences.

### Hard limits
1. ≤80 lines/function, cyclomatic complexity ≤8
2. ≤5 positional params, ≤12 branches, ≤6 returns
3. 100-char line length
4. No relative (`..`) imports
5. Tests in `/tests/` mirroring package structure

Bash scripts must use strict mode:
```bash
#!/bin/bash
set -euo pipefail
```

## Working on Code

### Incremental improvement
When modifying a file, improve what you touch. Don't refactor unrelated code—keep PRs focused.

Modernization targets:
- Type hints on function signatures: `make typecheck` runs ty with every rule enabled and must
  report 0 diagnostics; suppress one only with a rule-specific `# ty: ignore[rule]`
- `pathlib.Path` over `os.path` string manipulation
- f-strings over `.format()` or `%` formatting
- Context managers (`with`) for file/resource handling
- Early returns to reduce nesting
- Fix lint issues you encounter

### Git conventions
- Commit messages: imperative mood, ≤72 char subject (e.g., "Fix reentrancy false positive")
- One logical change per commit
- Prefix: `fix:`, `feat:`, `refactor:`, `test:`, `docs:` as appropriate

## Testing

- **Mock boundaries, not logic** - Only mock slow things (network, filesystem), non-deterministic things (time), or external services. Don't mock the code you're testing.
- **Verify tests catch failures** - Temporarily break code to verify the test fails, then fix it.

### Slither-specific
- Test detectors across Solidity 0.4.x–0.8.x
- Update snapshots: `tests/e2e/detectors/snapshots/`
- Use `compile_force_framework="solc"` when crytic-compile behavior changes
- **Run e2e tests early** when changing core classes (`Literal`, `Expression`, etc.)—snapshots capture exact `__str__` output, so behavioral changes break many tests

## Slither Internals

### APIs
- Use `contract.is_interface` not `contract.name.startswith("I")`
- Use `source_mapping.content` for source code access (handles byte/char offsets)
- Use `is` / `is not` for enum comparisons (`NodeType.X`, not `== NodeType.X`)
- CLI features should have Python API equivalents in the `Slither` class
- Whether a function returns msg.sender (`_msgSender()`, a copy, a call returning it):
  `returns_source(binding, msg_sender)` from `slither.analyses.returned_values`, not the
  function's name; `exact=False` for a data dependency instead of equality

### Traversal patterns
Detectors declare a traversal scope instead of iterating by hand (`slither/detectors/scope.py`,
CONTRIBUTING.md "Traversal scopes"): set `SCOPE` and implement its visit method.
- **Per-definition analysis** (naming, arithmetic, structure): `Scope.FUNCTION_DECLARATIONS` →
  `visit_function(function)`, each function and modifier once, including those declared only in
  base contracts (`contracts_derived` + `functions_declared` misses those)
- **Reachability analysis** (call graphs, taint): `Scope.REACHABLE_FUNCTIONS` →
  `visit_reachable_function(contract, function)`, the contract the function is reached in
- **Per contract**: `Scope.CONTRACTS` or `Scope.DERIVED_CONTRACTS` → `visit_contract(contract)`
- Only a detector that needs its own iteration leaves `SCOPE` unset and implements `_detect`
- `contract.functions` lists bindings: a function or modifier run in a contract.
  `binding.function` is the declaration it runs, `binding.contract` the contract it runs in,
  `binding.contract_declarer` the contract declaring it. Bindings of one declaration share its
  nodes, IR and SSA: `node.function` is the declaration, never the contract a node runs in.
  Key per-node state by `(binding, node)`, and process each body once with
  `contract.functions_and_modifiers_with_body`
- To follow a call, don't resolve dispatch or read `ir.function`: use the binding's `Call`s
  (`binding.calls`, `binding.calls_at(node)`, `binding.all_calls()`,
  `slither.core.declarations.binding`). `call.target` is what the call reaches in the binding's
  contract (`super.f()` and virtual calls included), `call.kind` (`CallKind`) says how,
  `call.inline_callee` is the body an internal or library call runs, `call.target_contract` the
  contract whose code runs, `call.caller` the binding making it. A function value (`f` used as
  a value) reaches `function_value(binding, node, f)`, a modifier statement
  `binding.modifier_of(statement)`
- Carry the binding through walks: `binding.all_bound_nodes()` pairs each node with the binding
  it runs in, `binding.operations_at(node)` lists a node's operations and those of its internal
  callees, and binding-dependent queries take it explicitly (`explain_tainted(var, binding,
  node)`, data dependency `value_*`, storage pointer queries). What an SSA body receives from its
  callers (entry arguments, STATE sources, storage pointer targets) is the binding's `SSALinks`
  (`SSALinks.refers_to(version)`, not `LocalIRVariable.refers_to`)
- Filter by `function.contract_declarer` only where a scope doesn't fit
- Deprecated: `high_level_calls`, `all_high_level_calls`, `HighLevelCall.destination_contract`,
  `Node.high_level_calls`, `Node.all_slithir_operations` and `Node.can_send_eth`. Use
  `[c for c in f.calls if c.is_high_level]`, `c.target_contract` and `f.operations_at(node)`

### Type handling
- Expand `isinstance()` checks rather than removing assertions
- Add type guards before accessing type-specific attributes in AST visitors
- Check local scope before broader scope when resolving identifiers
- **`ElementaryType` comparison pitfall**: `ElementaryType.__eq__` only matches other `ElementaryType` instances. `ElementaryType("uint256") in ["uint256"]` is **always False**. Convert to string first: `str(t) in ["uint256"]`

### SlithIR and SSA
- **Use `node.irs`** for most detectors—simpler, sufficient for most analyses
- **Use `node.irs_ssa`** only when you need precise data flow (tracking reassignments, taint analysis)
- SSA variables have `.index` (e.g., `x_0`, `x_1`) and `.non_ssa_version` to get the original
- `Phi` operations merge SSA versions at control flow joins (if/else, loops). Joins are block
  arguments: `node.ssa_block_params` are defined on entry of a node and each predecessor passes
  `pred.ssa_jump_args(node)`; the `BlockArgumentPhi` operations in `irs_ssa` are a read-only view
- Check SSA well-formedness with `verify_function_ssa` (`slither/slithir/utils/ssa_verifier.py`)
- **Data dependency**: Use `is_dependent(var, source, context)` from `slither.analyses.data_dependency`

### Detector quality
Minimize false positives over catching edge cases. Noisy detectors get disabled. Output must be actionable.

### Docstrings
Detectors use class attributes, not Google-style docstrings:
- `WIKI_TITLE`, `WIKI_DESCRIPTION`, `WIKI_EXPLOIT_SCENARIO`, `WIKI_RECOMMENDATION`
- Must be thorough—agents use these to decide which detectors apply
- `VULNERABLE_SOLC_VERSIONS` restricts detector to specific compiler versions
- Use `make_solc_versions(minor, patch_min, patch_max)` helper for version lists

## Notes

**Version verification**: When adding dependencies or CI actions, web search for current stable versions. Training data is stale—never assume a version from memory is current.

---

> Don't push until asked. Don't be hyperbolic in PR writeups.
