# Data dependency

Data dependency allows knowing if the value of a given variable is influenced by another variable's value.

Because smart contracts have a state machine based architecture, the results of the data dependency depend on the context (function/contract) of the analysis. Consider the following example:

```solidity
contract MyContract{
    uint a = 0;
    uint b = 0;

    function setA(uint input_a) public{
        a = input_a;
    }

    function setB() public{
        b = a;
    }

}
```

In this example, if we consider only `setA`, we have the following dependency:

- `a` is dependent on `input_a`

If we consider only `setB`, we have:

- `b` is dependent on `a`

If we consider the contract entirely (with all the functions), we have:

- `a` is dependent on `input_a`
- `b` is dependent on `a` and `input_a` (by transitivity)

`slither.analyses.data_dependency.data_dependency.is_dependent(variable, variable_source, context)` allows to know if `variable` is dependent on `variable_source` on the given context.

As a result, in our previous example, `is_dependent(b, a, funcA)` will return `False`, while `is_dependent(b, a, myContract)` will return `True`:

```python
from slither import Slither
from slither.analyses.data_dependency.data_dependency import is_dependent

slither = Slither('data_dependency_simple_example.sol')

myContract = slither.get_contract_from_name('MyContract')[0]
funcA = myContract.get_function_from_signature('setA(uint256)')
input_a = funcA.parameters[0]

a = myContract.get_state_variable_from_name('a')
b = myContract.get_state_variable_from_name('b')

print(f'{b.name} is dependant from {input_a.name}?: {is_dependent(b, a, funcA)}')
print(f'{b.name} is dependant from {input_a.name}?: {is_dependent(b, a, myContract)}')
```

## Context and field sensitivity

By default the dependencies are computed by a context- and field-sensitive analysis built on the
dataflow framework (`slither/analyses/dataflow/dependency.py`). It fills the same tables, so
`is_dependent`, `is_tainted`, `get_dependencies` and the other functions above work
unchanged. It differs from the previous analysis in three ways:

- Callers of an internal function don't share dependencies. Each function is summarized once in
  terms of its parameters, and the summary is instantiated at every call site.
- Struct fields, array elements and mapping entries are kept apart: reading `s.y` does not
  depend on a write to `s.x`. Locations are [access paths](./Architecture.md#analyses), followed
  through storage pointers and internal calls.
- Reads of storage are resolved over the writes of every function of the contract, which gives
  the dependencies across transactions.

```solidity
contract C {
    uint public r1;
    uint public r2;
    function id(uint v) internal pure returns (uint) { return v; }
    function f(uint a) public { r1 = id(a); }
    function g(uint b) public { r2 = id(b); }
}
```

Here `is_dependent(r1, b, C)` is `False`: only `f` writes `r1`, from its own argument. The
previous analysis merged both calls to `id` and returned `True`.

The previous, faster analysis is still available with `--context-insensitive-data-dependency`
on the command line, or `Slither(target, context_insensitive_data_dependency=True)` from Python.
