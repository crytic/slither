from enum import Enum


class Origin(Enum):
    """The source construct an operation was lowered from, when the operation alone does not
    say it (`arr.pop()` lowers to a `length - 1` Binary, `x++` to an addition)"""

    POP = "pop"
    PUSH = "push"
    CONTRACT_CODE = "contract_code"
    INCDEC_PRE = "incdec_pre"
    INCDEC_POST = "incdec_post"
    UNARY_MINUS = "unary_minus"
