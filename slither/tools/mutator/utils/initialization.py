from slither.core.expressions import Literal
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.variable import Variable
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.utils.source_mapping import source_of


def remove_initializations(mutator: AbstractMutator, *, literal: bool) -> MutationResult:
    """Patches removing the initial value of the contract's variables.

    literal selects the variables initialized with a literal (True) or with any other
    expression (False). Constants keep their initial value.
    """
    result: MutationResult = {}
    for variable in mutator.contract.state_variables_declared:
        if not variable.is_constant:
            line_source = variable.node_initialization
            _remove_initialization(mutator, result, variable, line_source, literal)

    for function in mutator.contract.functions_and_modifiers_declared:
        if not mutator.should_mutate_function(function):
            continue
        for local in function.local_variables:
            _remove_initialization(mutator, result, local, local, literal)
    return result


def _remove_initialization(
    mutator: AbstractMutator,
    result: MutationResult,
    variable: Variable,
    line_source: SourceMapping | None,
    literal: bool,
) -> None:
    expression = variable.expression
    if variable.initialized is not True or expression is None:
        return
    if isinstance(expression, Literal) is not literal or line_source is None:
        return
    line_no = source_of(line_source).lines[0]
    if line_no in mutator.dont_mutate_line:
        return
    start = source_of(variable).start
    old_str = source_of(variable).content
    end = source_of(expression).start + source_of(expression).length
    new_str = old_str[: old_str.find("=")]
    create_patch_with_line(result, mutator.in_file, start, end, old_str, new_str, line_no)
