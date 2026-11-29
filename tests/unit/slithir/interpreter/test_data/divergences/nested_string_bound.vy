# pragma version ^0.4.0
# xfail: Vyper frontend: String[N] and Bytes[N] types drop N, so the interpreter cannot check
# the bound of a string nested in a struct argument (it reads N from the parameter declaration)
# A struct argument whose String[32] field is longer than 32 bytes must revert (Vyper test
# types/test_struct.py)
struct Animal:
    location: address
    fur: String[32]

struct Human:
    location: address
    animal: Animal

@external
def fur_length(human: Human) -> uint256:
    return len(human.animal.fur)
