import abc
from collections.abc import Iterator
import logging
from pathlib import Path
from slither.core.cfg.node import Node
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.formatters.utils.patches import apply_patch, create_diff
from slither.tools.mutator.utils.patch import MutationResult, create_patch_with_line
from slither.tools.mutator.utils.testing_generated_mutant import test_patch
from slither.core.declarations import Contract, Function
from slither.utils.colors import red
from slither.utils.source_mapping import source_of

logger = logging.getLogger("Slither-Mutate")


class IncorrectMutatorInitialization(Exception):
    pass


class AbstractMutator(metaclass=abc.ABCMeta):
    NAME = ""
    HELP = ""

    def __init__(
        self,
        compilation_unit: SlitherCompilationUnit,
        timeout: int,
        testing_command: str,
        testing_directory: str | None,
        contract_instance: Contract,
        solc_remappings: str | None,
        verbose: bool,
        output_folder: Path,
        dont_mutate_line: list[int],
        rate: int = 10,
        seed: int | None = None,
        target_selectors: set[int] | None = None,
        target_modifiers: set[str] | None = None,
    ) -> None:
        self.compilation_unit = compilation_unit
        self.slither = compilation_unit.core
        self.seed = seed
        self.rate = rate
        self.test_command = testing_command
        self.test_directory = testing_directory
        self.timeout = timeout
        self.solc_remappings = solc_remappings
        self.verbose = verbose
        self.output_folder = output_folder
        self.contract = contract_instance
        self.in_file = source_of(self.contract).filename.absolute
        self.dont_mutate_line = dont_mutate_line
        self.target_selectors = target_selectors
        self.target_modifiers = target_modifiers
        # total revert/comment/tweak mutants that were generated and compiled
        self.total_mutant_counts = [0, 0, 0]
        # total caught revert/comment/tweak mutants
        self.caught_mutant_counts = [0, 0, 0]

        if not self.NAME:
            raise IncorrectMutatorInitialization(
                f"NAME is not initialized {self.__class__.__name__}"
            )

        if not self.HELP:
            raise IncorrectMutatorInitialization(
                f"HELP is not initialized {self.__class__.__name__}"
            )

        if rate < 0 or rate > 100:
            raise IncorrectMutatorInitialization(
                f"rate must be between 0 and 100 {self.__class__.__name__}"
            )

    def should_mutate_node(self, node: Node) -> bool:
        source = source_of(node)
        return (
            source.lines[0] not in self.dont_mutate_line
            and source.filename.absolute == self.in_file
        )

    def should_mutate_function(self, function: Function) -> bool:
        """Check if function/modifier should be mutated based on target_selectors"""
        if self.target_selectors is None:
            return True  # No filter, mutate all

        from slither.utils.function import get_function_id
        from slither.core.declarations import Modifier

        if isinstance(function, Modifier):
            # For modifiers, check if in target_modifiers set
            return bool(self.target_modifiers and function.name in self.target_modifiers)

        # For functions, check selector
        try:
            func_selector = get_function_id(function.solidity_signature)
            return func_selector in self.target_selectors
        except Exception:  # pylint: disable=broad-except
            return False

    def _mutable_nodes(self) -> Iterator[Node]:
        """The nodes of the contract's functions and modifiers that may be mutated"""
        for function in self.contract.functions_and_modifiers_declared:
            if self.should_mutate_function(function):
                yield from (node for node in function.nodes if self.should_mutate_node(node))

    def _replace_node(self, result: MutationResult, node: Node, new_str: str) -> None:
        """Add a patch replacing the source of node with new_str"""
        source = source_of(node)
        create_patch_with_line(
            result,
            self.in_file,
            source.start,
            source.start + source.length,
            source.content,
            new_str,
            source.lines[0],
        )

    @abc.abstractmethod
    def _mutate(self) -> MutationResult:
        """Abstract placeholder, will be overwritten by each mutator"""
        return {}

    def mutate(self) -> tuple[list[int], list[int], list[int]]:
        all_patches: MutationResult = {}

        # call _mutate implementation of different mutation types
        try:
            (all_patches) = self._mutate()
        except Exception as e:
            logger.error(red("%s mutator failed in %s: %s"), self.NAME, self.contract.name, str(e))

        if "patches" not in all_patches:
            logger.debug("No patches found by %s", self.NAME)
            return [0, 0, 0], [0, 0, 0], self.dont_mutate_line

        for file in all_patches["patches"]:  # Note: This should only loop over a single file
            original_txt = self.slither.source_code[file].encode("utf8")
            patches = all_patches["patches"][file]
            patches.sort(key=lambda x: x["start"])
            for patch in patches:
                # test the patch
                patch_was_caught = test_patch(
                    self.output_folder,
                    file,
                    patch,
                    self.test_command,
                    self.NAME,
                    self.timeout,
                    self.solc_remappings,
                    self.verbose,
                )

                # skip mutants that couldn't compile
                if patch_was_caught == 2:
                    continue

                # Add all mutants that could compile to the totals by type
                if self.NAME == "RR":
                    self.total_mutant_counts[0] += 1
                elif self.NAME == "CR":
                    self.total_mutant_counts[1] += 1
                else:
                    self.total_mutant_counts[2] += 1

                # count caught mutants
                if patch_was_caught == 1:
                    if self.NAME == "RR":
                        self.caught_mutant_counts[0] += 1
                    elif self.NAME == "CR":
                        self.caught_mutant_counts[1] += 1
                    else:
                        self.caught_mutant_counts[2] += 1

                # record uncaught mutants to skip known-under-tested lines
                if patch_was_caught == 0:
                    if self.NAME == "RR":
                        self.dont_mutate_line.append(patch["line_number"])
                    elif self.NAME == "CR":
                        self.dont_mutate_line.append(patch["line_number"])

                    patched_txt, _ = apply_patch(original_txt, dict(patch), 0)
                    diff = create_diff(self.compilation_unit, original_txt, patched_txt, file)
                    if not diff:
                        logger.info(f"Impossible to generate patch; empty {patches}")

                    # add uncaught mutant patches to a output file
                    with (self.output_folder / "patches_files.txt").open(
                        "a", encoding="utf8"
                    ) as patches_file:
                        patches_file.write(diff + "\n")

        return self.total_mutant_counts, self.caught_mutant_counts, self.dont_mutate_line
