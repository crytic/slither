from collections.abc import Iterable
from typing import Any


def unroll(list_to_unroll: Iterable[Any]) -> list[Any]:
    ret: list[Any] = []
    for x in list_to_unroll:
        if not isinstance(x, list):
            ret += [x]
        else:
            ret += unroll(x)
    return ret
