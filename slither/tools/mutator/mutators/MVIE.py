from slither.core.expressions import Literal
from slither.core.variables.variable import Variable
from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.utils.source_mapping import source_of
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line


class MVIE(AbstractMutator):
    NAME = "MVIE"
    HELP = "variable initialization using an expression"

    def _mutate(self) -> MutationResult:
        result: MutationResult = {}
        variable: Variable

        # Create fault for state variables declaration
        for variable in self.contract.state_variables_declared:
            if variable.initialized is True:
                # Cannot remove the initialization of constant variables
                if variable.is_constant:
                    continue

                if variable.expression is not None and not isinstance(variable.expression, Literal):
                    # Get the string
                    start = source_of(variable).start
                    stop = source_of(variable.expression).start
                    old_str = source_of(variable).content
                    new_str = old_str[: old_str.find("=")]
                    node_initialization = variable.node_initialization
                    if node_initialization is None:
                        continue
                    line_no = source_of(node_initialization).lines
                    if line_no[0] not in self.dont_mutate_line:
                        create_patch_with_line(
                            result,
                            self.in_file,
                            start,
                            stop + source_of(variable.expression).length,
                            old_str,
                            new_str,
                            line_no[0],
                        )

        for function in self.contract.functions_and_modifiers_declared:
            if not self.should_mutate_function(function):
                continue
            for variable in function.local_variables:
                if (
                    variable.initialized is True
                    and variable.expression is not None
                    and not isinstance(variable.expression, Literal)
                ):
                    # Get the string
                    start = source_of(variable).start
                    stop = source_of(variable.expression).start
                    old_str = source_of(variable).content
                    new_str = old_str[: old_str.find("=")]
                    line_no = source_of(variable).lines
                    if line_no[0] not in self.dont_mutate_line:
                        create_patch_with_line(
                            result,
                            self.in_file,
                            start,
                            stop + source_of(variable.expression).length,
                            old_str,
                            new_str,
                            line_no[0],
                        )
        return result
