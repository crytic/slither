Slither allows printing contracts information through its printers.

| Num | Printer             | Description                                                                                                      |
| --- | ------------------- | ---------------------------------------------------------------------------------------------------------------- |
| 1   | `call-graph`        | [Export the call-graph of the contracts to a dot file](#call-graph)                                              |
| 2   | `cfg`               | [Export the CFG of each functions](#cfg)                                                                         |
| 3   | `cheatcode`         | Print the usage of (Foundry) cheatcodes in the code.                                                             |
| 4   | `ck`                | Chidamber and Kemerer (CK) complexity metrics and related function attributes                                    |
| 5   | `constructor-calls` | [Print the constructors executed](#constructor-calls)                                                            |
| 6   | `contract-summary`  | [Print a summary of the contracts](#contract-summary)                                                            |
| 7   | `data-dependency`   | [Print the data dependencies of the variables](#data-dependencies)                                               |
| 8   | `declaration`       | Prototype showing the source code declaration, implementation and references of the contracts objects            |
| 9   | `dominator`         | Export the dominator tree of each functions                                                                      |
| 10  | `echidna`           | Export Echidna guiding information                                                                               |
| 11  | `entry-points`      | Print all the state-changing entry point functions of the contracts                                              |
| 12  | `evm`               | [Print the evm instructions of nodes in functions](#evm)                                                         |
| 13  | `function-id`       | [Print the keccak256 signature of the functions](#function-id)                                                   |
| 14  | `function-summary`  | [Print a summary of the functions](#function-summary)                                                            |
| 15  | `halstead`          | Computes the Halstead complexity metrics for each contract                                                       |
| 16  | `human-summary`     | [Print a human-readable summary of the contracts](#human-summary)                                                |
| 17  | `inheritance`       | [Print the inheritance relations between contracts](#inheritance)                                                |
| 18  | `inheritance-graph` | [Export the inheritance graph of each contract to a dot file](#inheritance-graph)                                |
| 19  | `loc`               | Count the total number lines of code (LOC), source lines of code (SLOC)                                          |
| 20  | `martin`            | Martin agile software metrics (Ca, Ce, I, A, D)                                                                  |
| 21  | `modifiers`         | Print the modifiers called by each function                                                                      |
| 22  | `not-pausable`      | Print functions that do not use whenNotPaused                                                                    |
| 23  | `pdg`               | [Export the program dependence graph of each function](#pdg)                                                     |
| 24  | `require`           | [Print the require and assert calls of each function](#require)                                                  |
| 25  | `slithir`           | [Print the slithIR representation of the functions](#slithir)                                                    |
| 26  | `slithir-ssa`       | [Print the SSA form of the slithIR representation of the functions](#slithir-ssa)                                |
| 27  | `variable-order`    | [Print the storage order of the state variables](#variable-order)                                                |
| 28  | `vars-and-auth`     | [Print the state variables written and the authorization of the functions](#variables-written-and-authorization) |

Several printers require xdot installed for visualization:

```
sudo apt install xdot
```

## Call Graph

`slither file.sol --print call-graph`

Export the call-graph of the contracts to a dot file

### Example

```
slither examples/printers/call_graph.sol --print call-graph
```

<img src="https://raw.githubusercontent.com/crytic/slither/master/examples/printers/call_graph.sol.dot.png">

The output format is [dot](https://www.graphviz.org/).
To visualize the graph:

```
xdot examples/printers/call_graph.sol.dot
```

To convert the file to svg:

```
dot examples/printers/call_graph.sol.dot -Tpng -o examples/printers/call_graph.sol.png
```

## CFG

Export the control flow graph of each function

`slither file.sol --print cfg`

### Example

The output format is [dot](https://www.graphviz.org/).
To visualize the graph:

```
xdot function.sol.dot
```

To convert the file to svg:

```
dot function.dot -Tsvg -o function.sol.png
```

## PDG

Export the program dependence graph of each function: its CFG nodes, labeled with their source,
with an edge from each node to the nodes depending on it. A solid edge, labeled with the value,
is a data dependence: the target reads a value the source defines (from the SSA def-use index,
looking through merges). A dashed edge is a control dependence: the source is a branch deciding
whether the target runs (from post-dominance).

`slither file.sol --print pdg`

One dot file per function, `Contract-function(args).pdg.dot`; with `--json`, the printer's
`additional_fields.graphs` has, per function, its `nodes` (`id`, `type`, `source`), its `data`
edges (`from`, `to`, the SSA `value` and its `variable`) and its `control` edges (`from`, `to`).

## Contract Summary

Output a quick summary of the contract.

`slither file.sol --print contract-summary`

### Example

```
slither examples/printers/quick_summary.sol --print contract-summary
```

<img src="https://raw.githubusercontent.com/crytic/slither/master/examples/printers/quick_summary.sol.png">

## Data Dependencies

Print the data dependencies of the variables
`slither file.sol --print data-dependency`

### Example

```
slither examples/printers/data_dependencies.sol --print data-dependency
```

```
Contract MyContract
+----------+----------------------+
| Variable |     Dependencies     |
+----------+----------------------+
|    a     |     ['input_a']      |
|    b     | ['input_b', 'input'] |
|    c     |          []          |
+----------+----------------------+

Function setA(uint256,uint256)
+--------------+--------------+
|   Variable   | Dependencies |
+--------------+--------------+
|   input_a    |      []      |
|   input_b    |      []      |
| MyContract:a | ['input_a']  |
| MyContract:b |      []      |
| MyContract:c |      []      |
+--------------+--------------+
Function setB(uint256)
+--------------+----------------------+
|   Variable   |     Dependencies     |
+--------------+----------------------+
|    input     |     ['input_b']      |
| MyContract:a |          []          |
| MyContract:b | ['input_b', 'input'] |
| MyContract:c |          []          |
+--------------+----------------------+
```

## Constructor Calls

`slither file.sol --print constructor-calls`

Print the calling sequence of constructors based on C3 linearization.

### Example

```
...
$ slither examples/printers/constructors.sol --print constructor-calls
[..]

Contact Name: test2
        Constructor Call Sequence:   test--> test2
 Constructor Definitions:

  contract name : test2
     constructor()public{
        a=10;
    }

  contract name : test
     constructor()public{
        a =5;
    }


Contact Name: test3
        Constructor Call Sequence:   test--> test2--> test3
 Constructor Definitions:

  contract name : test3
     constructor(bytes32 _name)public{
        owner = msg.sender;
        name = _name;
        a=20;
    }

  contract name : test2
     constructor()public{
        a=10;
    }

  contract name : test
     constructor()public{
        a =5;
    }
```

## Echidna

This printer is meant to improve [Echidna](https://github.com/crytic/echidna) code coverage. The printer is a WIP and is not yet used by Echidna.

## EVM

`slither file.sol --print evm`

Print the EVM representation of the functions

> **Note:** Requires `evm-cfg-builder` to be installed:
>
> ```
> pip install evm-cfg-builder
> ```

### Example

```
$ slither examples/printers/evm.sol --print evm

INFO:Printers:Contract Test
 Function Test.foo()
  Node: ENTRY_POINT None
  Source line 5:   function foo() public returns (address) {
  EVM Instructions:
   0x44: JUMPDEST
   0x45: CALLVALUE
   0x50: POP
   0x51: PUSH1 0x56
   0x53: PUSH1 0x98
   0x55: JUMP
   0x56: JUMPDEST
   0x57: PUSH1 0x40
   0x59: MLOAD
   0x5a: DUP1
   0x5b: DUP3
   0x5c: PUSH20 0xffffffffffffffffffffffffffffffffffffffff
   0x71: AND
   0x72: PUSH20 0xffffffffffffffffffffffffffffffffffffffff
   0x87: AND
   0x88: DUP2
   0x89: MSTORE
   0x8a: PUSH1 0x20
   0x8c: ADD
   0x8d: SWAP2
   0x8e: POP
   0x8f: POP
   0x90: PUSH1 0x40
   0x92: MLOAD
   0x93: DUP1
   0x94: SWAP2
   0x95: SUB
   0x96: SWAP1
   0x97: RETURN
   0x98: JUMPDEST
   0x99: PUSH1 0x0
   0xa2: POP
   0xa3: SWAP1
                        0xa4: JUMP
                Node: NEW VARIABLE from = msg.sender
                Source line 6:     address from = msg.sender;
                EVM Instructions:
                        0x9b: DUP1
                        0x9c: CALLER
                        0x9d: SWAP1
                        0x9e: POP
                Node: RETURN (from)
                Source line 7:     return(from);
                EVM Instructions:
                        0x9f: DUP1
                        0xa0: SWAP2
                        0xa1: POP
```

## Function ID

`slither file.sol --print function-id`
Print the keccack256 signature of the functions

### Examples

```
$ slither examples/printers/authorization.sol --print function-id
INFO:Printers:
MyContract:
+---------------+------------+
|      Name     |     ID     |
+---------------+------------+
| constructor() | 0x90fa17bb |
| mint(uint256) | 0xa0712d68 |
+---------------+------------+
```

## Function Summary

`slither file.sol --print function-summary`

Output a summary of the contract showing for each function:

- What are the visibility and the modifiers
- What are the state variables read or written
- What are the calls

### Example

```
slither tests/backdoor.sol --print function-summary
```

```
[...]

Contract C
Contract vars: []
Inheritances:: []

+-----------------+------------+-----------+----------------+-------+---------------------------+----------------+
|     Function    | Visibility | Modifiers |      Read      | Write |       Internal Calls      | External Calls |
+-----------------+------------+-----------+----------------+-------+---------------------------+----------------+
| i_am_a_backdoor |   public   |     []    | ['msg.sender'] |   []  | ['selfdestruct(address)'] |       []       |
+-----------------+------------+-----------+----------------+-------+---------------------------+----------------+

+-----------+------------+------+-------+----------------+----------------+
| Modifiers | Visibility | Read | Write | Internal Calls | External Calls |
+-----------+------------+------+-------+----------------+----------------+
+-----------+------------+------+-------+----------------+----------------+
```

## Human Summary

`slither file.sol --print human-summary`

Print a human-readable summary of the contracts

### Example

```
slither examples/printers/human_printer.sol --print human-summary
```

<img src="https://raw.githubusercontent.com/crytic/slither/master/examples/printers/human_printer.sol.png">

## Inheritance

`slither file.sol --print inheritance`
Print the inheritance relations between contracts

### Example

```
slither examples/printers/inheritances.sol --print inheritance
```

<img src="https://raw.githubusercontent.com/crytic/slither/master/examples/printers/inheritances.sol.png">

## Inheritance Graph

`slither file.sol --print inheritance-graph`

Output a graph showing the inheritance interaction between the contracts.

### Example

```
$ slither examples/printers/inheritances.sol --print inheritance-graph
[...]
INFO:PrinterInheritance:Inheritance Graph: examples/DAO.sol.dot
```

The output format is [dot](https://www.graphviz.org/).
To visualize the graph:

```
xdot examples/printers/inheritances.sol.dot
```

To convert the file to svg:

```
dot examples/printers/inheritances.sol.dot -Tsvg -o examples/printers/inheritances.sol.png
```

<img src="https://raw.githubusercontent.com/crytic/slither/master/examples/printers/inheritances_graph.sol.png">

Indicators:

- If a contract has multiple inheritance, the connecting edges will be labelled in order of declaration.
- Functions highlighted orange override a parent's function.
- Functions which do not override each other directly (but collide due to multiple inheritance) will be emphasized at the bottom of the affected contract node in grey font.
- Variables highlighted red overshadow a parent's variable declaration.
- Variables of type `contract` specify the contract name in parentheses in a blue font.

## Modifiers

`slither file.sol --print modifiers`

Print the modifiers called by each function.

### Example

```
$ slither examples/printers/modifier.sol --print modifiers
INFO:Printers:
Contract C
+-------------+-------------+
|   Function  |  Modifiers  |
+-------------+-------------+
| constructor |      []     |
|     set     | ['isOwner'] |
+-------------+-------------+
```

## Require

`slither file.sol --print require`

Print the require and assert calls of each function.

### Example

```
$ slither examples/printers/require.sol --print require
INFO:Printers:
Contract Lib
+----------+--------------------------------------+
| Function |          require or assert           |
+----------+--------------------------------------+
|   set    | require(bool)(msg.sender == s.owner) |
+----------+--------------------------------------+
INFO:Printers:
Contract C
+-------------+--------------------------------------+
|   Function  |          require or assert           |
+-------------+--------------------------------------+
| constructor |                                      |
|     set     | require(bool)(msg.sender == s.owner) |
+-------------+--------------------------------------+
```

## SlithIR

`slither file.sol --print slithir`

Print the slithIR representation of the functions

The output is the [SlithIR text format](../api/SlithIR-text.md), which `slither file.slithir`
analyzes without a compiler. The text is in the printer's log message, and in its `description`
in the JSON output:

```
slither file.sol --print slithir --json - | jq -r '.results.printers[0].description' > file.slithir
```

### Example

```
$ slither examples/printers/slihtir.sol --print slithir
slithir.module {version = 1, language = solidity, compiler = "0.4.24"}

slithir.library @UnsafeMath {
  slithir.func public @add(%a: uint256, %b: uint256) -> (uint256) attributes {view, pure} {
  ^bb0 entry_point:
    slithir.br ^bb1
  ^bb1 return:
    %0 = slithir.add %a, %b : uint256
    slithir.return %0
  }
  ...
}

slithir.contract @MyContract {
  slithir.state @balances : mapping<address, uint256> {visibility = internal}
  slithir.func public @transfer(%to: address, %val: uint256) {
  ^bb0 entry_point:
    slithir.br ^bb1
  ^bb1 expression:
    %ref.0 = slithir.index @MyContract.balances[msg.sender] {points_to = @MyContract.balances} : uint256
    %2 = slithir.call.library contract @UnsafeMath, "min"(%ref.0, %val) {nargs = 1, target = func @UnsafeMath.min(uint256, uint256)} : uint256
    ...
  }
}
```

## SlithIR-SSA

`slither file.sol --print slithir-ssa`

Print the SSA form of the SlithIR, in the same format: SSA versions are written `%x#1`, and the
variables merged at a join are the parameters of its block (`^bb4(%x#3):`), which each
predecessor passes (`slithir.br ^bb4(%x#2)`).

## Variable order

`slither file.sol --print variable-order`

Print the storage order of the state variables

### Example

```
$ slither tests/check-upgradability/contractV2_bug.sol --print variable-order
INFO:Printers:
ContractV2:
+-------------+---------+
|     Name    |   Type  |
+-------------+---------+
| destination | uint256 |
|    myFunc   | uint256 |
+-------------+---------+

```

## Variables written and authorization

`slither file.sol --print vars-and-auth`

Print the variables written and the checks on `msg.sender` of each function, and whether the
function is protected: whether an arbitrary caller cannot complete it (`Function.is_protected`,
which also follows checks through `_msgSender()` and modifiers).

### Example

```
...
$ slither examples/printers/authorization.sol --print vars-and-auth
[..]
INFO:Printers:
Contract MyContract
+-------------+-------------------------+----------------------------------------+-----------+
| Function    | State variables written | Conditions on msg.sender               | Protected |
+-------------+-------------------------+----------------------------------------+-----------+
| constructor | ['owner']               | []                                     | yes       |
| mint        | ['balances']            | ['require(bool)(msg.sender == owner)'] | yes       |
+-------------+-------------------------+----------------------------------------+-----------+
```
