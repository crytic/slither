# Interpreter

`slither.slithir.interpreter.Interpreter` executes the SlithIR of Solidity and Vyper contracts.
Its state follows the EVM: storage words are laid out the way the compiler lays them out, and
calldata, return data, logs and revert data are ABI encoded. Results can therefore be compared
byte for byte with the compiled bytecode. With `ssa=True` it runs the SSA form (`node.irs_ssa`
and block arguments) instead of `node.irs`.

```python
from eth_abi import encode
from eth_utils import keccak
from slither import Slither
from slither.slithir.interpreter import Interpreter

counter = Slither("Counter.sol").get_contract_from_name("Counter")[0]
interpreter = Interpreter(counter.compilation_unit, ssa=True)

sender = 0x1000
_, address = interpreter.deploy(counter, sender)
data = keccak(text="add(uint256)")[:4] + encode(["uint256"], [42])
result = interpreter.transact(sender, address, data)
print(result.success, result.output.hex(), result.logs)
```

`deploy` takes the constructor arguments ABI encoded (`args_data`) and returns the
transaction result and the new address. `transact` sends a message call and returns a
`TxResult` (`success`, `output`, `logs`). `storage_of(address)` reads the storage of a
deployed contract. Calldata, constructor arguments, return data and `abi.decode` are decoded with the
ABI coder of the contract's file: v2 validates value types and reverts, v1 (`pragma abicoder
v1`, or no coder pragma before solc 0.8.0) truncates them, reads a bool as a non-zero word and
panics (0x21) on an enum out of range. Operations the interpreter does not model raise `Unsupported`.

## Compiler pipelines

The interpreter runs a Solidity unit like the solc pipeline it was compiled with
(`compilation_unit.legacy_codegen`, legacy when unknown):

- constructors: the legacy code generator runs the state variable initializers of the whole
  hierarchy, then evaluates the base constructor arguments (most derived first), then runs the
  constructors; via-IR evaluates the arguments first, then initializes each contract right before
  its constructor runs. (The solc documentation lists the arguments first for legacy too; the EVM
  shows otherwise.)
- a modifier that runs `_` several times: legacy keeps one set of parameters and return
  variables across the runs, via-IR gives each run the original parameters and zeroed return
  variables. In SSA mode, a legacy rerun starts from the latest versions of both.
- `delete b[i]` of `bytes` in memory: legacy before solc 0.8.37 clears the 32 bytes from the
  element.
- an allocation that would move the free memory pointer past `2**64 - 1` panics (0x41) via-IR;
  legacy runs out of gas.

Not modelled, since they show only through inline assembly or raw storage of function pointers:
`delete` of a struct also clearing the padding of its slots and the cleanup of dirty bits
(via-IR), and the values of internal function pointers (code offsets in legacy, sequential IDs
via-IR).

## Differential fuzzing

`slither.slithir.interpreter.difffuzz` compares the interpreter with the bytecode that solc or
Vyper produces, run in [revm](https://github.com/bluealloy/revm). It deploys each contract in both,
sends the same transactions and compares the success, return data, logs and storage. It needs
`pyrevm`, which is in the `test` dependency group (`uv sync --group test`, Python < 3.13).

```bash
# Generated Solidity programs, seeds 0 to 99; --ssa also runs the SSA form
python -m slither.slithir.interpreter.difffuzz generate --seed 0 --count 100 --via-ir --ssa
# Generated Vyper programs
python -m slither.slithir.interpreter.difffuzz vyper --seed 0 --count 100
# The deployable contracts of existing files
python -m slither.slithir.interpreter.difffuzz files contracts/*.sol --solc 0.8.28 --via-ir
```

A seed always generates the same program and the same transactions, so a mismatch reproduces
from its seed (`--keep DIR` keeps the generated programs). `--via-ir` compiles through Yul
(solc >= 0.8.13) instead of the legacy code generator; SlithIR and the interpreter follow the
pipeline of the compilation unit. `--trace` also compares every storage slot the EVM wrote (slow). `--json`
prints one JSON line per program. The command exits with 1 when any program mismatches, makes the
interpreter fail or crashes.

The unit tests run the fuzzer on fixed seeds (`tests/unit/slithir/interpreter/difffuzz`). Set
`SLITHIR_FUZZ_SEEDS` to run the generated Solidity programs on more seeds.
