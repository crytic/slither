# SlithIR

Slither translates Solidity an intermediate representation, SlithIR, to enable high-precision analysis via a simple API. It supports taint and value tracking to enable detection of complex patterns.

SlithIR is a work in progress, although it is usable today. New developments in SlithIR are driven by needs identified by new detector modules. Please help us bugtest and enhance SlithIR!

## What is an IR?

In language design, compilers often operate on an “intermediate representation” (IR) of a language that carries extra details about the program as it is parsed. For example, a compiler creates a parse tree of a program that represents a program as written. However, the compiler can continue to enrich this tree with information, such as taint information, source location, and other items that could have impacted an item from control flow. Additionally, languages such as Solidity have inheritance, meaning that functions and methods may be defined outside the scope of a given contract. An IR could linearize these methods, allowing additional transformations and processing of the contract’s source code.

A demonstrative example would be LLVM’s IR vs C or x86 code. While C will clearly demonstrate a function call, it may be missing details about the underlying system, the path to a location, and so on. Likewise, while an analog to the same call would be clear in x86, this would lose all transient details of which variables and which path an application had taken to arrive at a specific call. LLVM’s IR solves this by abstracting away the specific details of a call instruction, while still capturing the variables, environmental state, and other values that lead to this position. In this way, LLVM can perform additional introspection of the resulting code, and use these analyses to drive other optimizations or information to other passes of the compiler.

## Why does Slither translate to an IR?

Solidity is a quirky language with a number of edge cases, both in terms of syntax and semantics. By translating to an IR, Slither normalizes many of these quirks to better analyze the contract. For example, Solidity’s grammar defines an array push as a function call to the array. A straightforward representation of this semantic would be indistinguishable from a normal function call. Slither, in contrast, treats array pushes as a specific operation, allowing further analysis of the accesses to arrays and their impact to the security of a program. Moreover, the operators in SlithIR have a hierarchy, so, for example in a few lines of code you can track all the operators that write to a variable, which makes it trivial to write precise taint analysis.

Additionally, Slither can include non-trivial variable tracking by default by translating to an IR. This can build richer representations of contracts and allow for deeper analysis of potential vulnerabilities. For example, answering the question “can a user control a variable” is central to uncovering more complex vulnerabilities from a static position. Slither will propagate information from function parameters to program state in an iterative fashion, which captures the control flow of information across potentially multiple transactions. In this way, Slither can enrich information and statically provide a large amount of assurance to contracts that standard vulnerabilities exist and are reachable under certain conditions.

## Compiler pipeline

solc compiles Solidity with one of two pipelines, the legacy code generator or the IR-based one
(`--via-ir`, `settings.viaIR`), whose semantics differ in a few places
([IR-based codegen changes](https://docs.soliditylang.org/en/latest/ir-breaking-changes.html)).
`compilation_unit.via_ir` gives the pipeline of a unit: `True` or `False` as crytic-compile read it
from the solc arguments, the standard JSON input or the Hardhat/Foundry build-info, and `None`
when it is unknown (for instance after crytic-compile's standard export) or for Vyper. SlithIR
follows the unit's pipeline (`compilation_unit.legacy_codegen`); **an unknown pipeline is solc's
default, the legacy code generator**. The `evaluation-order` detector reports the code whose result
depends on it.

Operands are evaluated in the order of the pipeline when one of them has side effects
(assignments, `++`/`--`, `delete`, `new` contracts, events and calls of functions that are not
`pure` or `view`); code without side effects keeps the source order. Measured with the EVM as the
oracle (solc 0.4.24 to 0.8.39, `tests/unit/slithir/interpreter/test_data/evaluation_order`):

| Construct | legacy | via-IR |
| --- | --- | --- |
| binary operators (arithmetic, bitwise, comparisons, shifts, `**`, checked or not) | right to left | left to right |
| `addmod`, `mulmod` arguments | right to left | left to right |
| event arguments | indexed ones right to left, then the others left to right | left to right |
| named arguments `f({b: .., a: ..})` | parameter order | source order |
| internal call through a function value (`g()(x)`) or of a function attached with `using for` (`r().f(x)`) | arguments, then the callee | callee, then arguments |
| assignments, compound assignments (including `push() =`) | right-hand side, then the target's bases and indices | same |
| external calls, `new`, call options | target, options (source order), arguments | same |
| other calls, tuples, array literals, `abi.encode*`, custom errors, `return (a, b)`, index bases | left to right | same |

A value read before a later side effect is copied to a temporary, as in `t + f()` when `f`
writes `t`. With the legacy code generator, operands that can both revert are also evaluated
in its order, since the first to revert gives the revert data.

## Conditionals and short circuits

`c ? a : b` (Vyper: `a if c else b`) evaluates one branch, and `a && b` / `a || b` (Vyper: `and`,
`or`) evaluate `b` only when `a` does not decide. Once every declaration of a compilation unit is
analyzed, each function's CFG is rewritten so that these operators are branches
(`slither/utils/control_flow_lowering.py`):

- in an `if` or loop condition they become jumps to the node's successors: `if (a && f()) S` is
  `IF(a) -> IF(f()) -> S`, re-evaluated on each iteration of a loop;
- in any other statement their value is computed into a variable by nodes before it: `x = a &&
  f()` is `short_circuit_0 = a; IF(short_circuit_0) -> short_circuit_0 = f(); x =
  short_circuit_0`, and `x = c ? a : b` is `IF(c) -> ternary_0 = a | ternary_0 = b; x =
  ternary_0`;
- the operands the pipeline evaluates before them are computed first, into `operand_N`
  variables, when the order matters (side effects, or both can revert).

`&&` and `||` stay operators when their right operand can neither have side effects nor revert:
no call of any kind, assignment, `++`/`--`, `delete`, `new`, conditional, division or modulo by a
value that can be zero, checked arithmetic, enum conversion, or index access other than into a
mapping or a fixed array at a literal index in range. No Boolean literal is created. The generated
nodes keep the statement's source mapping and carry `node.expression_control_flow`, which groups
them with their statement: cyclomatic complexity counts them as the statement (with the decisions
the statement's conditionals made in Slither's previous splitting).

The interpreter follows the pipeline for what is not in the IR: the order of state
variable initializers and base constructors, the parameters and return variables of a body run
several times by a modifier, `delete` of a `bytes` element and the limit of the free memory
pointer (see [Interpreter](Interpreter.md)).

## Example

`$ slither file.sol --print slithir` will output the IR for every function.

```sh
$ slither examples/printers/slihtir.sol --printers slithir
Contract UnsafeMath
 Function add(uint256,uint256)
  Expression: a + b
  IRs:
   TMP_0(uint256) = a + b
   RETURN TMP_0
 Function min(uint256,uint256)
  Expression: a - b
  IRs:
   TMP_0(uint256) = a - b
   RETURN TMP_0
Contract MyContract
 Function transfer(address,uint256)
  Expression: balances[msg.sender] = balances[msg.sender].min(val)
  IRs:
   REF_3(uint256) -> balances[msg.sender]
   REF_1(uint256) -> balances[msg.sender]
   TMP_1(uint256) = LIBRARY_CALL, dest:UnsafeMath, function:min, arguments:['REF_1', 'val']
   REF_3 := TMP_1
  Expression: balances[to] = balances[to].add(val)
  IRs:
   REF_3(uint256) -> balances[to]
   REF_1(uint256) -> balances[to]
   TMP_1(uint256) = LIBRARY_CALL, dest:UnsafeMath, function:add, arguments:['REF_1', 'val']
   REF_3 := TMP_1
```

## SlithIR Specification

### Variables

- `StateVariable`
- `LocalVariable`
- `Constant` (`string` or `int`)
- `SolidityVariable`
- `TupleVariable`
- `TemporaryVariable` (variables added by SlithIR)
- `ReferenceVariable` (variables added by SlithIR, for mapping/index accesses)

In the following we use:

- `LVALUE` can be: `StateVariable`, `LocalVariable`, `TemporaryVariable`, `ReferenceVariable` or `TupleVariable`
- `RVALUE` can be: `StateVariable`, `LocalVariable`, `Constant`, `SolidityVariable`, `TemporaryVariable` or `ReferenceVariable`

### Operators

- All the operators inherit from `Operation` and have a `read` attribute returning the list of variables read (see [slither/slithir/operations/operation.py](https://github.com/crytic/slither/blob/master/slither/slithir/operations/operation.py)).
- All the operators writing to a `LVALUE` inherit from `OperationWithLValue` and have the `lvalue` attribute (see [slither/slithir/operations/lvalue.py](https://github.com/crytic/slither/blob/master/slither/slithir/operations/lvalue.py)).

#### Assignment

- `LVALUE := RVALUE`
- `LVALUE := Tuple`
- `LVALUE := Function` (for dynamic function)

#### Binary Operation

- `LVALUE = RVALUE ** RVALUE`
- `LVALUE = RVALUE * RVALUE`
- `LVALUE = RVALUE / RVALUE`
- `LVALUE = RVALUE % RVALUE`
- `LVALUE = RVALUE + RVALUE`
- `LVALUE = RVALUE - RVALUE`
- `LVALUE = RVALUE << RVALUE`
- `LVALUE = RVALUE >> RVALUE`
- `LVALUE = RVALUE & RVALUE`
- `LVALUE = RVALUE ^ RVALUE`
- `LVALUE = RVALUE | RVALUE`
- `LVALUE = RVALUE < RVALUE`
- `LVALUE = RVALUE > RVALUE`
- `LVALUE = RVALUE <= RVALUE`
- `LVALUE = RVALUE >= RVALUE`
- `LVALUE = RVALUE == RVALUE`
- `LVALUE = RVALUE != RVALUE`
- `LVALUE = RVALUE && RVALUE`
- `LVALUE = RVALUE -- RVALUE`

#### Unary Operation

- `LVALUE = ! RVALUE`
- `LVALUE = ~ RVALUE`

#### Index

- `REFERENCE -> LVALUE [ RVALUE ]`

Note: The reference points to the memory location

#### Index Range

- `LVALUE = INDEX_RANGE RVALUE [ RVALUE? : RVALUE? ]`

A slice of a calldata array or of calldata bytes (`msg.data[4:]`, `data[a:b]`). A missing
start is 0, a missing end is the length; the slice reverts when start > end or end > length.
`LVALUE` has the type of the sliced variable (its calldata slice).

#### Member

- `REFERENCE -> LVALUE . RVALUE`
- `REFERENCE -> CONTRACT . RVALUE`
- `REFERENCE -> ENUM . RVALUE`

Note: The reference points to the memory location

#### New Operators

- `LVALUE = NEW_ARRAY ARRAY_TYPE DEPTH(:int)`

`ARRAY_TYPE` is a [solidity_types](https://github.com/crytic/slither/tree/master/slither/core/solidity_types)

`DEPTH` is used for arrays of multiple dimensions.

- `LVALUE = NEW_CONTRACT CONSTANT`
- `LVALUE = NEW_STRUCTURE STRUCTURE`
- `LVALUE = NEW_ELEMENTARY_TYPE ELEMENTARY_TYPE`

`ELEMENTARY_TYPE` is defined in [slither/core/solidity_types/elementary_type.py](https://github.com/crytic/slither/blob/master/slither/core/solidity_types/elementary_type.py)

#### Push Operator

- `PUSH LVALUE RVALUE`
- `PUSH LVALUE Function` (for dynamic function)

#### Delete Operator

- `DELETE LVALUE`

#### Conversion

- `CONVERT LVALUE RVALUE TYPE`

TYPE is a [solidity_types](https://github.com/crytic/slither/tree/master/slither/core/solidity_types)

#### Unpack

- `LVALUE = UNPACK TUPLEVARIABLE INDEX(:int)`

#### Array Initialization

- `LVALUE = INIT_VALUES`

`INIT_VALUES` is a list of `RVALUE`, or a list of lists in case of a multidimensional array.

#### Calls Operators

In the following, `ARG` is a variable as defined in [SlithIR#variables](https://github.com/crytic/slither/wiki/SlithIR#variables)

- `LVALUE = HIGH_LEVEL_CALL DESTINATION FUNCTION [ARG, ..]`
- `LVALUE = LOW_LEVEL_CALL DESTINATION FUNCTION_NAME [ARG, ..]`

`FUNCTION_NAME` can only be `call`/`delegatecall`/`codecall`

- `LVALUE = SOLIDITY_CALL SOLIDITY_FUNCTION [ARG, ..]`

`SOLIDITY_FUNCTION` is defined in [slither/core/declarations/solidity_variables.py](https://github.com/crytic/slither/blob/master/slither/core/declarations/solidity_variables.py)

- `LVALUE = INTERNAL_CALL FUNCTION [ARG, ..]`
- `LVALUE = INTERNAL_DYNAMIC_CALL FUNCTION_TYPE [ARG, ..]`

`INTERNAL_DYNAMIC_CALL` represents the pointer of function. The visibility of its
`FUNCTION_TYPE` tells an internal pointer (a function of the contract) from an external one (an
address and a selector, called with a message call).

`FUNCTION_TYPE` is defined in [slither/core/solidity_types/function_type.py](https://github.com/crytic/slither/blob/master/slither/core/solidity_types/function_type.py)

- `LVALUE = LIBRARY_CALL DESTINATION FUNCTION_NAME [ARG, ..]`
- `LVALUE = EVENT_CALL EVENT_NAME [ARG, ..]`
- `LVALUE = SEND DESTINATION VALUE`
- `TRANSFER DESTINATION VALUE`

Optional arguments:

- `GAS` and `VALUE` for `HIGH_LEVEL_CALL` / `LOW_LEVEL_CALL`.

Base constructor calls: the arguments a contract gives to the constructors of its bases, in its
inheritance list (`contract B is A(1)`) or on its constructor (`constructor() A(1)`), are
`INTERNAL_CALL`s to the base constructors in the base constructor call nodes at the start of
its constructor (`explicit_base_constructor_calls_statements`), most derived base first. A
contract without a constructor that gives such arguments gets an implicit constructor
(`is_implicit_constructor`) holding them. As in solc, these arguments are all evaluated, from
the most derived contract to the most base one, before any constructor runs; the constructors
then run following the linearization, most base first.

#### Return

- `RETURN RVALUE`
- `RETURN TUPLE`
- `RETURN None`

`Return None` represents an empty return statement.

#### Condition

- `CONDITION RVALUE`

`CONDITION` holds the condition in a conditional node.
