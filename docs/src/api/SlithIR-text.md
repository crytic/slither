# SlithIR text format

SlithIR is printed as text in an MLIR-like syntax, which Slither parses back and loads without
a compiler:

```bash
slither contract.sol --print slithir        # the IR
slither contract.sol --print slithir-ssa    # its SSA form
# the printer writes to the log, so take its text from the JSON output
slither contract.sol --print slithir --json - \
  | jq -r '.results.printers[0].description' > contract.slithir
slither contract.slithir   # analyze the IR, no compiler involved
```

```python
from slither.slithir.text import print_compilation_unit, build_compilation_unit

text = print_compilation_unit(compilation_unit, ssa=False)  # ssa=True adds the SSA form
unit = build_compilation_unit(text)                          # a SlitherCompilationUnit
```

The pipeline has explicit stages (see [Architecture](./Architecture.md)): source -> compiler AST
-> (solc_parsing, lowering) -> SlithIR -> SSA -> analyses. Loading text enters at the SlithIR
stage: the builder creates the contracts, state variables, functions, CFG nodes and operations the
text describes, then runs the same passes as the Solidity frontend (read/write sets, dominators,
SSA unless the text provides it, data dependency). Objects get source mappings into the text, so
detector results point at lines of the `.slithir` file. Nodes built from text have no expression
(`node.expression` is `None`).

Printing and parsing are inverses: for every unit of the solc parsing test corpus,
`print(build(print(unit))) == print(unit)` and the rebuilt IR is structurally equal to the
original (`slither.slithir.text.compare`), for the IR and for the SSA form
(`tests/unit/slithir/text/test_round_trip.py`).

## Example

```
slithir.module {version = 1, language = solidity, compiler = "0.8.28"}

slithir.contract @Vault {
  slithir.state @balances : mapping<address, uint256> {visibility = internal}
  slithir.func public @withdraw(%amount: uint256) {
    slithir.var %ok: bool {from_tuple = 0}
  ^bb0 entry_point:
    slithir.br ^bb1
  ^bb1 if:
    %ref.0 = slithir.index @Vault.balances[msg.sender] {points_to = @Vault.balances} : uint256
    %0 = slithir.ge %ref.0, %amount : bool
    slithir.cond_br %0, ^bb2, ^bb3
  ^bb2 variable {decl = %ok}:
    %tuple.0 = slithir.call.low_level msg.sender, "call"("":string) {value = %amount} : (bool, bytes)
    %ok = slithir.unpack %tuple.0[0]
    slithir.br ^bb3
  ^bb3 end_if:
    slithir.exit
  }
}
```

## Structure

- A file is a `slithir.module` header followed by top level declarations, contracts and top
  level functions. The header gives the language, the compiler version, `via_ir = true|false`
  when the solc pipeline is known (see [SlithIR](SlithIR.md#compiler-pipeline)) and `ssa`.
- A function is a list of blocks. Block `^bbN` is CFG node `N`; its label names the node kind
  (`if`, `if_loop`, `expression`, `return`, `try`, `catch_error`, ...). The first block is the
  entry, unless the function's attributes say otherwise (`entry = ^bb3`, `entry = none`).
- Every block ends with a terminator: `slithir.br` to its successors, `slithir.cond_br` for an
  `if` or a loop condition (true successor first), `slithir.return`, or `slithir.exit` when
  control leaves the function otherwise (end of the body, revert, throw). `cond_br` is the
  node's `Condition` operation.
- An operation is `[lvalue =] slithir.<mnemonic> operands [{attributes}] [: type]`. The result
  type is written for IR variables (temporaries, references, tuples); named variables have their
  declared type.
- Attributes are MLIR attribute dictionaries: `{key = value, flag}`.

## Lexical structure

The format is line oriented: a newline ends a declaration, a block label or an operation.
`//` starts a comment. Blank lines and indentation are not significant.

| Token | Form | Example |
| --- | --- | --- |
| identifier | `[A-Za-z_$][A-Za-z0-9_$]*`, possibly dotted | `uint256`, `C.S`, `msg.sender`, `slithir.add` |
| variable | sigil + identifier or JSON string, optional `#`index | `%a`, `%a#2`, `@C.x#1`, `%"a.b"` |
| IR variable | `%`n, `%ref.`n, `%tuple.`n | `%3`, `%ref.0`, `%tuple.1` |
| block | `^bb`n | `^bb4` |
| number | `-?[0-9]+` | `-5` |
| string | JSON string | `"transfer"` |

## Grammar

```
file        := "slithir.module" attrs NL item*      -- version, language, compiler, ssa
item        := alias | struct | enum | event | error | const | function | contract
attrs       := "{" (KEY ["=" value]),* "}"

contract    := ("slithir.contract"|"slithir.interface"|"slithir.library") SYMBOL [attrs] "{" NL
               member* "}" NL                       -- abstract, name, bases, linearized, calls, layout
member      := alias | struct | enum | event | error | function
             | "slithir.state" SYMBOL ":" type [attrs] NL   -- visibility, constant, immutable, location,
                                                    --   value
alias       := "slithir.alias" SYMBOL "=" type NL
struct      := "slithir.struct" SYMBOL "(" decl,* ")" NL
enum        := "slithir.enum" SYMBOL "(" NAME,* ")" NL
event       := "slithir.event" SYMBOL "(" decl,* ")" [attrs] NL           -- anonymous
error       := "slithir.error" SYMBOL "(" decl,* ")" NL
const       := "slithir.const" SYMBOL ":" type [attrs] NL               -- name, value
decl        := [VAR ":"] type [LOCATION | "none"] [attrs]                 -- from_tuple, indexed

function    := ("slithir.func"|"slithir.modifier") [VISIBILITY] SYMBOL "(" decl,* ")"
               ["->" "(" decl,* ")"] ["attributes" attrs] ["{" NL body* block* "}"] NL
               -- attributes: view, pure, payable, virtual, shadowed, shadows, unimplemented,
               --   implicit, unlisted, kind, language, scope, from, entry
body        := "slithir.var" decl NL                -- a local listed by the function
             | "slithir.local" decl NL              -- a local the IR uses but the function does not list
             | ("slithir.modifier_call"|"slithir.base_constructor_call") operand attrs NL
                                                    -- entry, nodes, inheritance_list
             | "slithir.ssa_signature" "(" VAR,* ")" "->" "(" VAR,* ")" NL
block       := BLOCK ["(" param,* ")"] KIND [attrs] ":" NL operation* ["ssa:" NL operation*]
               terminator                           -- checked, unchecked, yul, dead, decl, asm, clause,
                                                    -- dispatch, entry_args (SSA, entry block)
param       := VAR ":" type                         -- SSA block parameter
terminator  := "slithir.br" successor,* NL | "slithir.cond_br" operand "," successor "," successor NL
             | "slithir.exit" NL | (a slithir.return operation)
successor   := BLOCK ["(" VAR,* ")"]                -- SSA: arguments of the successor's parameters

type        := base ("[" [NUMBER | "max" NUMBER] "]")*
base        := ELEMENTARY | NAME                    -- contract, struct, enum or alias: C, C.S, S
             | "mapping" "<" type "," type ">"
             | "function" "(" type,* ")" ["external"] ["->" "(" type,* ")"]
             | "type" "<" type ">" | "(" type,* ")"  -- type information, tuple
             | "none" | STRING                      -- unknown / the compiler's raw type string
             | "func" funcref                       -- a function used as a type (selectors)

operand     := VAR [refers]
             | (NUMBER | STRING | "true" | "false") ":" ELEMENTARY ["orig" "(" STRING ["," UNIT] ")"]
             | "[" operand,* "]"
             | "contract" SYMBOL | "struct" SYMBOL | "enum" SYMBOL | "type" type
             | "func" funcref | ("event"|"error"|"revert"|"error_value") sigref | "solfn" STRING
             | IDENT                                -- Solidity variable: this, msg.sender, ...
refers      := "{" operand,* "}"                    -- SSA storage pointer aliases
funcref     := "@" [CONTRACT ["::" DECLARER] "."] [SCOPE "."]* NAME "(" type,* ")"
sigref      := "@" [CONTRACT "."] NAME "(" type,* ")"
operation   := [VAR,+ "="] "slithir." MNEMONIC ... [attrs] [":" type] NL
                                                    -- SSA: the lvalue, then the results
result      := ("weak"|"state"|"alias") "(" value,+ ")" -- the previous version, then the sources
value       := operand [":" type [attrs]]           -- a value of another function: its type, points_to
```

## Variables

| Form | Meaning |
| --- | --- |
| `%name` | local variable (parameter, return value or `var`/`local`); `%name#i` is its SSA version *i* |
| `%n`, `%ref.n`, `%tuple.n` | IR temporaries (`TMP_n`), references (`REF_n`) and tuples (`TUPLE_n`); a reference's target is its `points_to` attribute |
| `@C.name` | state variable declared by contract `C`; `@C.name#i` is its SSA version (shared by the functions of the contract) |
| `@name` | top level constant |
| `msg.sender`, `this`, … | Solidity variables |

Constants carry their type (`1:uint256`, `"abc":string`, `true:bool`); `orig(...)` keeps the
literal as written (`1000000000000000000:uint256 orig("1", ether)`), or the literal-only
expression a constant is folded from (`11:uint256 orig("(-(-5.2 % 3)) * 5")`,
`"0x68371d…":bytes32 orig("keccak256(\"something\")")`, whose preimage the builder recovers).

In Solidity functions, value type parameters and return values are in `memory` and value type
locals in the `default` location: the text writes a location only when it differs (`none` when
there is none). The names in a dotted reference (`@C.x`, `@C.f(...)`) must be plain identifiers.

Functions are referenced by contract, declaring contract (for inherited copies: every contract
has its own copy of the functions it inherits), Yul scope, name and parameter types:
`@C.f(uint256)`, `@C::A.g()`, `@f(uint256)` (top level). Contracts that share a name in one
compilation unit get a `$n` suffix in the text and keep their real name in the `name` attribute.

## Operations

| Operation | Text |
| --- | --- |
| Assignment | `LV = slithir.assign v [{rtype = T}]` |
| Binary | `LV = slithir.OP a, b`, OP in `add sub mul div mod pow shl shr and or xor lt gt le ge eq ne land lor`; checked arithmetic follows the block (`checked`/`unchecked`) |
| Unary | `LV = slithir.not v` (`!`), `LV = slithir.bnot v` (`~`) |
| Index / Member | `LV = slithir.index base[index]`, `LV = slithir.member base, "name":string` |
| Length / CodeSize / Delete | `LV = slithir.length v`, `slithir.codesize v`, `slithir.delete v` |
| IndexRange | `LV = slithir.index_range base {start = v, end = v}`: the calldata slice `base[start:end]` |
| Condition / Return | `slithir.condition v` (folded into `cond_br` when it ends an `if`), `slithir.return [v, ...]` |
| EventCall | `slithir.emit "Name"(args)` |
| InitArray | `LV = slithir.init_array [v, ...]` |
| InternalCall | `[LV =] slithir.call funcref(args) [{nargs, names, dispatch}]` |
| InternalDynamicCall | `[LV =] slithir.call.indirect v(args) {ftype = T, value, gas}` |
| HighLevelCall / LibraryCall | `[LV =] slithir.call.external dest, "name"(args) {target, value, gas, default, call_id, names, skip_contract_check, dispatch}` (`default` and `skip_contract_check`: Vyper's `default_return_value` and `skip_contract_check`); `slithir.call.library contract @L, ...` |
| LowLevelCall | `LV = slithir.call.low_level dest, "call"(args) {value, gas}` |
| SolidityCall | `[LV =] slithir.call.builtin "require(bool)"(args) [{returns = (T, ...)}]`; `slithir.revert_error @C.Err(uint256)(args)` reverts with a custom error; `LV = slithir.error_value @C.Err(uint256)(args)` is the ABI encoding of the error (the error of `require(bool, error)`), which does not revert |
| Send / Transfer | `LV = slithir.send dest {value = v}`, `slithir.transfer dest {value = v}` |
| TypeConversion / Unpack | `LV = slithir.convert v to T`, `LV = slithir.unpack tuple[n]` |
| New | `slithir.new_array T[](args)`, `slithir.new_contract @C(args) {value, salt}`, `slithir.new_struct @C.S(args)`, `slithir.new_elementary bytes(args)` |
| Placeholder | `slithir.placeholder`: SSA only, the `_` of a modifier (its state results are what the modified body may change) |
| Catch | `[LV =] slithir.catch Error`, `Panic`, `any`: entry of a catch clause |
| Nop | `slithir.nop` |

### Dispatch

A body declared in a contract runs in every contract inheriting it, and some references reach
a different function in each (`slither.core.declarations.dispatch`). The text keeps the form
that is the same in all of them, the dispatch site, next to the target it reaches in the
printed contract:

- a call: `dispatch = KIND funcref from @D`, KIND `virtual` (the most derived override),
  `static` (a private function or a qualified `A.f`) or `super`; funcref is what the name binds
  to seen from D, the contract declaring the body;
- a block: `dispatch = [funcref -> KIND funcref from @D, ...]` for each function the block's IR
  uses as a value, or `funcref -> several` when the block refers to it through different
  sites.

In `Derived`'s copy of a `Base` body calling `hook()`, which `Derived` overrides:

```
slithir.call @Derived.hook()() {dispatch = virtual @Base.hook() from @Base}
```

## SSA

`print_compilation_unit(unit, ssa=True)` writes `ssa` in the module attributes and, in each
block, the SSA operations after an `ssa:` line; functions list their SSA parameters with
`slithir.ssa_signature`. The builder then keeps this SSA as written. `--print slithir-ssa`
writes the SSA operations alone. There are no phi operations (see [SSA](SlithIR-SSA.md)):

- Merges at control-flow joins are typed block parameters: `^bb3(%x#3: uint256, @C.s#2: uint256)
  end_if:` declares them and each predecessor passes their values on its edge, `slithir.br
  ^bb3(%x#1, @C.s#1)`; `slithir.cond_br %c, ^bb2(%x#1), ^bb3(%x#2)` passes arguments per
  successor.
- The entry block's parameters are the function's parameters (version 0) and the state
  variables it reads; `entry_args` lists, per parameter, the values it receives from outside the
  function: the arguments of the internal callers, and a state variable's initial version and
  versions at the end of every function. A value of another function carries its type, and a
  reference its target: `%"C.f(uint256)::x"#3: uint256`, `%ref.1: S {points_to = %a#1}`.
- An operation lists the versions it defines besides its lvalue after it, and the `results`
  attribute gives each one's kind and values: the previous version, then the sources. `weak` is
  the variable written through a reference (defined before the operation, which writes into
  it), `alias` what a storage pointer written through may alias (its source is the pointer),
  `state` a state variable a call, placeholder or storage-writing assembly builtin may change
  (its sources are the end versions of the callee, or of every function). An operation has an
  lvalue when it lists one more name than results.

```
  ^bb0(%x#0: uint256, @C.s#1: uint256, @C.arr#1: uint256[]) entry_point {entry_args = [[%"C.h(uint256)::y"#0], [@C.s#0, @C.s#3], [@C.arr#0, @C.arr#2]]}:
    slithir.br ^bb1
  ^bb1 if:
    %0 = slithir.gt %x#0, 1:uint256 : bool
    slithir.cond_br %0, ^bb2, ^bb3(%x#0)
  ^bb2 expression:
    %x#1 = slithir.assign 2:uint256
    slithir.br ^bb3(%x#1)
  ^bb3(%x#2: uint256) end_if:
    %1, @C.s#2 = slithir.call @C.g(uint256)(%x#2) {results = [state(@C.s#1, @C.s#3)]} : uint256
    %ref.0 = slithir.index @C.arr#1[0:uint256] {points_to = @C.arr#2} : uint256
    %ref.0, @C.arr#2 = slithir.assign %1 {points_to = @C.arr#2, results = [weak(@C.arr#1)]} : uint256
    slithir.exit
```

Try/catch: the `try` block holds the call, its successors are the `catch_normal` block
(`clause = success(...)`, one entry per returned value, `none` when unnamed) and the
`catch_error` blocks (`clause = error(%reason)`, `panic(%code)`, `any(%data)` or `any()`), which
all join at `end_try`. Without `ssa` the builder computes the SSA form itself, like the Solidity
frontend.

## Known limits

- Expressions, using-for directives, imports and pragmas are not part of the format: the IR is
  already lowered.
- The compiler's type string of a call (`type_call`) is not kept.
- Function overrides (`overrides`/`overridden_by`) and import placeholders
  (`import "alias"` operands) are not represented.
