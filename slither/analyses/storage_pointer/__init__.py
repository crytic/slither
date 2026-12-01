"""
Points-to analysis of storage and memory references (the package keeps its historical
name): what each storage pointer, memory reference and reference variable may refer to.

The analysis is
- flow-sensitive: it runs on the SSA form, where each version of a pointer has its own
  targets (`p = a; p.x = 1; p = b; p.y = 2` writes a.x then b.y);
- field- and index-sensitive: targets are access paths such as `s.items[k].amount`, with
  symbolic keys and k-limited length (`domain`);
- interprocedural: bottom-up summaries over the call graph's strongly connected
  components map storage parameters to what a function returns, reads and writes; each
  call site substitutes its own arguments (context-sensitive), so a library function
  shared by several state variables only writes, for each caller, what it passes;
- sound for inline assembly: `x.slot := v` makes x point to slot v for a constant v and
  to unknown storage otherwise.

Memory references point to the caller's argument (a parameter root) or to allocation
sites (`AllocRoot`: `new`, literals, declarations, copies of storage or calldata, decoded
data); a memory reference stored into memory is returned by loads of that location;
writes through an allocation site are weak. Data dependency
(slither.analyses.dataflow.dependency_transfer) takes the paths of storage and memory
references from this analysis.

It covers internal and library calls (inlined internal library functions and
DELEGATECALLed public ones alike receive storage slots), modifiers, returns of storage
references (tuples included), `.push()` references and legacy uninitialized storage
pointers (slot 0). `STORAGE_POINTERS` (an analysis of slither.analyses.manager) runs it on
a compilation unit once its SSA is built and merges the state variables accessed through
storage pointers into the read/write sets of the nodes.

Queries (paths are `slither.analyses.access_path.AccessPath`):
- `points_to_paths(f, v)`: paths of a storage reference of f (an SSA version: at its
  definition; a variable: union of its versions), parameter roots unresolved;
- `resolved_points_to(f, v)` / `points_to(f, v)`: the same with parameter roots bound
  to every caller's arguments, as paths / as state variables;
- `may_alias(f, a, b)`: whether two references of f may overlap;
- `store_targets(f, ir)`: (paths, strong) of a write through a reference; strong when it
  overwrites exactly one known location;
- `call_info(f, ir)`, `call_site_state_writes(f, ir)`, `call_site_state_reads(f, ir)`:
  what a call of f does through the storage it passes;
- `call_state_variable_nodes(f, ir)`: per state variable, the callee nodes that access it,
  each callee walked with the bindings of its call chain;
- `function_summary(f)`, `transitive_state_variables_written/read(f)`,
  `context_free_state_variables_written/read(f)`,
  `node_state_variables_written_through_parameters(f, node)`,
  `storage_call_dependencies(f)`: the read/write sets and data dependencies built on it.
"""

from slither.analyses.storage_pointer.api import (
    call_info,
    call_site_state_reads,
    call_site_state_writes,
    call_state_variable_nodes,
    context_free_state_variables_read,
    context_free_state_variables_written,
    function_summary,
    may_alias,
    node_state_variables_written_through_parameters,
    points_to,
    points_to_paths,
    resolved_points_to,
    storage_call_dependencies,
    storage_pointer_result,
    store_targets,
    transitive_state_variables_read,
    transitive_state_variables_written,
)
from slither.analyses.storage_pointer.solver import STORAGE_POINTERS

__all__ = [
    "STORAGE_POINTERS",
    "call_info",
    "call_site_state_reads",
    "call_site_state_writes",
    "call_state_variable_nodes",
    "context_free_state_variables_read",
    "context_free_state_variables_written",
    "function_summary",
    "may_alias",
    "node_state_variables_written_through_parameters",
    "points_to",
    "points_to_paths",
    "resolved_points_to",
    "storage_call_dependencies",
    "storage_pointer_result",
    "store_targets",
    "transitive_state_variables_read",
    "transitive_state_variables_written",
]
