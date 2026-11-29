# SlithIR text format

SlithIR can be printed as text, parsed back, and loaded into Slither without a compiler:

```bash
# dump the IR (the printer writes to the log, so take its text from the JSON output)
slither contract.sol --print slithir-text --json - \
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
detector results point at lines of the `.slithir` file. Nodes built from text have no expression (`node.expression` is `None`).

Printing and parsing are inverses: for every unit of the solc parsing test corpus,
`print(build(print(unit))) == print(unit)` and the rebuilt IR is structurally equal to the
original (`slither.slithir.text.compare`), for the IR and for the SSA form
(`tests/unit/slithir/text/test_round_trip.py`).

## Example

```
slithir 1
compiler solidity "0.8.28"

contract Vault {
    state balances: mapping(address => uint256) internal
    function withdraw(%amount: uint256 memory) public {
        var %ok: bool default from_tuple 0
        entry 0
        node 0 ENTRYPOINT -> 1
        node 1 VARIABLE decl %ok -> 2
            $TUPLE_0: (bool, bytes) = LOW_LEVEL_CALL msg.sender "call"("":string) type_call "tuple(bool,bytes memory)" value %amount
            %ok = UNPACK $TUPLE_0 index 0
        node 2 EXPRESSION
            $REF_0: uint256 -> @Vault.balances = INDEX @Vault.balances, msg.sender
            $REF_0: uint256 -> @Vault.balances = $REF_0 - %amount
    }
}
```

## Lexical structure

The format is line oriented: a newline ends a declaration, a node header or an operation.
`//` starts a comment. Blank lines and indentation are not significant.

| Token | Form | Example |
|---|---|---|
| identifier | `[A-Za-z_$][A-Za-z0-9_$]*`, possibly dotted | `uint256`, `C.S`, `msg.sender` |
| variable | sigil + identifier or JSON string, optional `#`index | `%a`, `%a#2`, `@C.x#1`, `$TMP_3`, `%"a.b"` |
| number | `-?[0-9]+` | `-5` |
| string | JSON string | `"transfer"` |

## Grammar

```
file        := "slithir" "1" ["ssa"] NL "compiler" ("solidity"|"vyper") STRING NL item*
item        := alias | struct | enum | event | error | "const" NAME ":" type NL | function | contract

contract    := ["abstract"] ("contract"|"interface"|"library") NAME ["named" STRING]
               ["is" NAMES] ["linearized" NAMES] ["calls" "(" NAMES ")"] "{" NL member* "}" NL
member      := alias | struct | enum | event | error | "layout" NUMBER NL
             | "state" NAME ":" type VISIBILITY ["constant"] ["immutable"] [LOCATION] NL | function
alias       := "type" NAME "is" type NL
struct      := "struct" NAME "{" decl ("," decl)* "}" NL
enum        := "enum" NAME "{" NAME ("," NAME)* "}" NL
event       := "event" NAME "(" [decl ["indexed"] ("," ...)*] ")" ["anonymous"] NL
error       := "error" NAME "(" decls ")" NL
decl        := [VAR ":"] type [LOCATION] ["from_tuple" (NUMBER|"none")]

function    := ("function"|"modifier") NAME "(" decls ")" ["returns" "(" decls ")"] attribute* "{" NL
               body* "}" NL
attribute   := VISIBILITY | "view" | "pure" | "payable" | "virtual" | "shadowed" | "shadows"
             | "unimplemented" | "unlisted" | "implicit" | "kind" KIND | "language" ("solidity"|"vyper"|"yul")
             | "scope" "(" STRING,* ")" | "from" CONTRACT
body        := "var" decl NL                  -- a local listed by the function
             | "local" decl NL                -- a local the IR uses but the function does not list (Yul)
             | ("modifier_call"|"base_constructor_call") operand "entry" N "nodes" "(" N,* ")"
               ["inheritance_list"] NL      -- base constructor arguments of the inheritance list
             | "ssa_params" "(" VAR,* ")" "returns" "(" VAR,* ")" NL
             | "entry" N NL
             | node
node        := "node" N NODE_TYPE ["checked"|"unchecked"] ["yul"] ["dead"] ["decl" VAR]
               ["asm" STRING] [clause] ["params" "(" VAR,* ")"] ["->" son ("," son)*] NL
               operation* ["ssa" NL operation*]
clause      := "clause" ("success"|"error"|"panic"|"any") "(" (VAR|"none"),* ")"
son         := N ["args" "(" VAR,* ")"]                -- SSA: arguments of the son's params

type        := base ("[" [NUMBER] "]")*
base        := ELEMENTARY | NAME                         -- contract, struct, enum or alias: C, C.S, S
             | "mapping" "(" type "=>" type ")"
             | "function" "(" types ")" ["external"] ["returns" "(" types ")"]  -- internal by default
             | "type" "(" type ")" | "(" types ")"       -- tuple
             | "none" | STRING                           -- unknown / the compiler's raw type string
             | "func" funcref                            -- a function used as a type (selectors)

operand     := VAR [refers]
             | (NUMBER | STRING | "true" | "false") ":" ELEMENTARY ["orig" "(" STRING ["," UNIT] ")"]
             | "[" operand,* "]"
             | "contract" NAME | "struct" NAME | "enum" NAME | "type" type
             | "func" funcref | ("event"|"error"|"revert"|"errorvalue") sigref | "solfn" STRING | "import" STRING
             | IDENT                                     -- Solidity variable: this, msg.sender, ...
refers      := "{" operand,* "}"                         -- SSA storage pointer aliases
funcref     := [CONTRACT [":" DECLARER] "."] [SCOPE "."]* NAME "(" types ")"
sigref      := [CONTRACT "."] NAME "(" types ")"

operation   := [lvalue "="] rhs NL
lvalue      := VAR [":" type] ["->" operand]             -- type and points-to of $ variables
```

## Variables

| Sigil | Meaning |
|---|---|
| `%name` | local variable (parameter, return value or `var`/`local`); `%name#i` is its SSA version *i* |
| `@C.name` | state variable declared by contract `C`; `@C.name#i` is its SSA version (shared by the functions of the contract) |
| `@name` | top level constant |
| `$TMP_n`, `$REF_n`, `$TUPLE_n` | IR temporaries, references and tuples; a reference's target is written after `->` where it is assigned. The `$` sigil is used only for these three forms |
| `msg.sender`, `this`, … | Solidity variables |

Constants carry their type (`1:uint256`, `"abc":string`, `true:bool`); `orig(...)` keeps the
literal as written (`1000000000000000000:uint256 orig("1", ether)`).

The names in a dotted reference (`@C.x`, `C.f(...)`) must be plain identifiers.

Functions are referenced by contract, declaring contract (for inherited copies: every contract has
its own copy of the functions it inherits), Yul scope, name and parameter types:
`func C.f(uint256)`, `func C:A.g()`, `func f(uint256)` (top level).
Contracts that share a name in one compilation unit get a `$n` suffix in the text and keep their
real name in the header (`contract Lib$1 named "Lib"`).

## Operations

| Operation | Text |
|---|---|
| Assignment | `LV = ASSIGN v [rtype T]` |
| Binary | `LV = a OP b` (`+ - * / % ** << >> & ^ \| < > <= >= == != && \|\|`); checked arithmetic follows the node (`checked`/`unchecked`) |
| Unary | `LV = ! v`, `LV = ~ v` |
| Index / Member | `LV = INDEX base, index`, `LV = MEMBER base, "name":string` |
| Length / CodeSize | `LV = LENGTH v`, `LV = CODESIZE v` |
| IndexRange | `LV = INDEX_RANGE base [start v] [end v]`: the calldata slice `base[start:end]` (bounds default to 0 and the length; reverts if start > end or end > length) |
| Delete | `LV = DELETE v` |
| Condition / Return | `CONDITION v`, `RETURN [v, ...]` |
| EventCall | `EMIT "Name"(args)` (an anonymous event logs no signature topic) |
| InitArray | `LV = INIT_ARRAY [v, ...]` |
| InternalCall | `[LV =] INTERNAL_CALL funcref(args) type_call T [names(...)]` |
| InternalDynamicCall | `[LV =] INTERNAL_DYNAMIC_CALL v(args) ftype T [value v] [gas v]` |
| HighLevelCall / LibraryCall | `[LV =] HIGH_LEVEL_CALL dest "name"(args) [target f] type_call T [value v] [gas v]`; `LIBRARY_CALL contract L ...` |
| LowLevelCall | `LV = LOW_LEVEL_CALL dest "call"(args) type_call T [value v] [gas v]` |
| SolidityCall | `[LV =] SOLIDITY_CALL solfn "require(bool)"(args) type_call T`; custom errors: `SOLIDITY_CALL revert C.Err(uint256)(args)`; the error operand of `require(bool,error)`: `LV = SOLIDITY_CALL errorvalue C.Err(uint256)(args)` (its ABI encoding, no revert) |
| Send / Transfer | `LV = SEND dest value v`, `TRANSFER dest value v` |
| TypeConversion | `LV = CONVERT v to T` |
| Unpack | `LV = UNPACK tuple index n` |
| NewArray / NewContract / NewStructure / NewElementaryType | `LV = NEW_ARRAY T[](args)`, `NEW_CONTRACT C(args) [value v] [salt v]`, `NEW_STRUCT C.S(args)`, `NEW_ELEMENTARY bytes(args)` |
| Phi / PhiCallback | `LV = PHI(v, ...) nodes(n, ...)`, `LV = PHI_CALLBACK(v, ...) nodes(n) callee k base v` (`k`: index of the call in the node's SSA operations, `none` for a modifier's placeholder); a temporary among the operands (a caller's argument) carries its type: `$TMP_1: uint256` |
| Catch | `[LV =] CATCH Error`, `CATCH Panic`, `CATCH any`: entry of a catch clause, LV receives the decoded revert data |
| Nop | `NOP` |

Optional fields (`nargs` when the argument count differs from the arguments, `names(...)` for
named arguments) are printed only when set.

## SSA

With `slithir 1 ssa`, each node may end with an `ssa` section holding its SSA operations, and
functions list their SSA parameters with `ssa_params`. The builder then keeps this SSA as written.
Merges at control-flow joins are block parameters: `params(...)` on the node header declares
them and each predecessor passes their values after the son's id (`-> 3 args(%x#1, @C.s#2)`).
The phi view of the parameters (`BlockArgumentPhi`) is not printed: the builder recreates it at
the start of the node's SSA operations.

Try/catch: the TRY node holds the call, its sons are the CATCH_NORMAL node (`clause success(...)`,
one entry per returned value, `none` when unnamed) and the CATCH_ERROR nodes (`clause error(%reason)`,
`clause panic(%code)`, `clause any(%data)` or `clause any()`), which all join at ENDTRY.
Without the `ssa` header the builder computes the SSA form itself, like the Solidity frontend.

## Known limits

- Expressions, using-for directives, imports and pragmas are not part of the format: the IR is
  already lowered.
- Function overrides (`overrides`/`overridden_by`) and import placeholders
  (`import "alias"` operands) are not represented.
