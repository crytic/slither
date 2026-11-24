from collections import defaultdict
from typing import TypedDict


class MutationPatch(TypedDict):
    start: int
    end: int
    old_string: str
    new_string: str
    line_number: int


# file -> patches applying to that file
MutationPatches = dict[str, list[MutationPatch]]
# Result of a mutator: {"patches": {file: [patch, ...]}} (empty when nothing was mutated)
MutationResult = dict[str, MutationPatches]


def create_patch_with_line(
    result: MutationResult,
    file: str,
    start: int,
    end: int,
    old_str: str | bytes,
    new_str: str | bytes,
    line_no: int,
) -> None:
    if isinstance(old_str, bytes):
        old_str = old_str.decode("utf8")
    if isinstance(new_str, bytes):
        new_str = new_str.decode("utf8")
    p: MutationPatch = {
        "start": start,
        "end": end,
        "old_string": old_str,
        "new_string": new_str,
        "line_number": line_no,
    }
    if "patches" not in result:
        result["patches"] = defaultdict(list)
    if p not in result["patches"][file]:
        result["patches"][file].append(p)
