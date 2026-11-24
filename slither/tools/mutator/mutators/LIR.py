from slither.core.expressions import Literal
from slither.core.variables.variable import Variable
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.core.solidity_types import ElementaryType
from slither.exceptions import SlitherException


def _literal_replacements(variable: Variable) -> list[str]:
    """Values replacing the literal initializing variable: its type's bounds, then 1 or -1.

    The list is computed for each variable: values of other variables' types do not apply, and
    values are strings so that the one equal to the current literal is skipped.
    """
    variable_type = variable.type
    if not isinstance(variable_type, ElementaryType):
        return []
    try:
        bounds = [variable_type.min, variable_type.max]
    except SlitherException:
        # No integer bounds (bool, address, string, ...)
        return []
    replacements = [str(bound) for bound in bounds if bound is not None]
    if str(variable_type).startswith("uint"):
        replacements.append("1")
    elif str(variable_type).startswith("int"):
        replacements.append("-1")
    return replacements


class LIR(AbstractMutator):
    NAME = "LIR"
    HELP = "Literal Integer Replacement"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        variable: Variable

        # Create fault for state variables declaration
        for variable in self.contract.state_variables_declared:
            if variable.initialized is True:
                # Cannot remove the initialization of constant variables
                if variable.is_constant:
                    continue

                if isinstance(variable.expression, Literal):
                    literal_replacements = _literal_replacements(variable)
                    # Get the string
                    start = source_of(variable).start
                    stop = start + source_of(variable).length
                    old_str = source_of(variable).content
                    node_initialization = variable.node_initialization
                    if node_initialization is None:
                        continue
                    line_no = source_of(node_initialization).lines
                    if line_no[0] not in self.dont_mutate_line:
                        for value in literal_replacements:
                            old_value = old_str[old_str.find("=") + 1 :].strip()
                            if old_value != value:
                                new_str = f"{old_str.split('=')[0]}= {value}"
                                create_patch_with_line(
                                    result,
                                    self.in_file,
                                    start,
                                    stop,
                                    old_str,
                                    new_str,
                                    line_no[0],
                                )

        for function in self.contract.functions_and_modifiers_declared:
            if not self.should_mutate_function(function):
                continue
            for variable in function.local_variables:
                if variable.initialized is True and isinstance(variable.expression, Literal):
                    literal_replacements = _literal_replacements(variable)
                    start = source_of(variable).start
                    stop = start + source_of(variable).length
                    old_str = source_of(variable).content
                    line_no = source_of(variable).lines
                    if line_no[0] not in self.dont_mutate_line:
                        for new_value in literal_replacements:
                            old_value = old_str[old_str.find("=") + 1 :].strip()
                            if old_value != new_value:
                                new_str = f"{old_str.split('=')[0]}= {new_value}"
                                create_patch_with_line(
                                    result,
                                    self.in_file,
                                    start,
                                    stop,
                                    old_str,
                                    new_str,
                                    line_no[0],
                                )
        return result
