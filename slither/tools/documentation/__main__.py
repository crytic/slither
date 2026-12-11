from __future__ import annotations

import argparse
import logging
import os
import uuid
from typing import TYPE_CHECKING
from crytic_compile import cryticparser
from slither import Slither
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Function

from slither.formatters.utils.patches import create_patch, apply_patch, create_diff
from slither.utils import codex

if TYPE_CHECKING:
    from openai import OpenAI

logging.basicConfig()
logging.getLogger("Slither").setLevel(logging.INFO)

logger = logging.getLogger("Slither")


def parse_args() -> argparse.Namespace:
    """Parse the documentation generator's command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Generate NatSpec comments for Solidity functions using OpenAI. Changes are saved as patches by default.",
        usage="%(prog)s [options] project",
    )

    parser.add_argument("project", help="Solidity source file or project directory.")

    parser.add_argument(
        "--overwrite",
        help="Write generated comments directly to the source files.",
        action="store_true",
        default=False,
    )

    parser.add_argument(
        "--force-answer-parsing",
        help="Add a missing closing */ to a comment when the model finishes its response.",
        action="store_true",
        default=False,
    )

    parser.add_argument(
        "--include-tests",
        help="Generate comments for test and mock files too.",
        action="store_true",
        default=False,
    )

    parser.add_argument(
        "--retry",
        help="Maximum attempts per function (default: %(default)s). Each retry raises the sampling temperature by 0.1, up to 1.",
        type=int,
        default=1,
    )

    # Add default arguments from crytic-compile
    cryticparser.init(parser)

    codex.init_parser(parser, always_enable_codex=True)

    return parser.parse_args()


def _use_tab(char: str) -> bool | None:
    """Identify tab or space indentation from the character before a function."""
    if char == " ":
        return False
    if char == "\t":
        return True
    return None


def _format_natspec(
    answer: str, starting_column: int, use_tab: bool | None, force_and_stopped: bool
) -> str | None:
    """Extract a NatSpec block comment and indent it to match the function."""
    if answer.count("/**") != 1:
        return None
    if answer.count("*/") != 1:
        if force_and_stopped:
            answer += "*/"
        else:
            return None
    if answer.find("/**") > answer.find("*/"):
        return None
    answer = answer[answer.find("/**") : answer.find("*/") + 2]
    answer_lines = answer.splitlines()
    # The source already supplies the indentation for the first line.

    space_char = "\t" if use_tab else " "

    if len(answer_lines) > 0:
        answer = (
            answer_lines[0]
            + "\n"
            + "\n".join(
                [space_char * (starting_column - 1) + line for line in answer_lines[1:] if line]
            )
        )
        answer += "\n" + space_char * (starting_column - 1)
        return answer
    return answer_lines[0]


def _handle_function(
    function: Function,
    client: OpenAI,
    overwrite: bool,
    all_patches: dict,
    logging_file: str | None,
    slither: Slither,
    retry: int,
    force: bool,
) -> bool:
    if (
        function.source_mapping.is_dependency
        or function.has_documentation
        or function.is_constructor_variables
    ):
        return overwrite
    instructions = "Return one Solidity NatSpec /** ... */ comment using only @notice and @dev."
    srcmap = function.source_mapping
    src = function.compilation_unit.core.source_code[srcmap.filename.absolute]
    first_char_index = len(
        src.encode("utf8")[: srcmap.start].decode("utf8")
    )  # convert byte offset to char offset
    prev_char = src[first_char_index - 1]

    use_tab = _use_tab(prev_char)
    if use_tab is None and srcmap.starting_column > 1:
        logger.info("Unexpected character %r before %s.", prev_char, function.canonical_name)
        if overwrite:
            logger.info("Switching to patch files because the indentation is unclear.")
            overwrite = False

    if logging_file:
        codex.log_codex(logging_file, f"Q: {instructions}\n{srcmap.content}")

    answer_processed: str | None = None
    for attempt in range(retry):
        answer = client.responses.create(
            instructions=instructions,
            input=srcmap.content,
            model=slither.codex_model,
            temperature=min(slither.codex_temperature + attempt * 0.1, 1),
            max_output_tokens=slither.codex_max_tokens,
            store=False,
        )

        if logging_file:
            codex.log_codex(logging_file, "A: " + str(answer))

        if answer.status == "completed":
            answer_processed = _format_natspec(
                answer.output_text, srcmap.starting_column, use_tab, force
            )
            if answer_processed:
                break

        logger.info(
            "Attempt %d of %d produced no usable NatSpec comment for %s.",
            attempt + 1,
            retry,
            function.canonical_name,
        )
        logger.info(answer)

    if not answer_processed:
        return overwrite

    create_patch(
        all_patches, srcmap.filename.absolute, srcmap.start, srcmap.start, "", answer_processed
    )

    return overwrite


def _handle_compilation_unit(
    slither: Slither,
    client: OpenAI,
    compilation_unit: SlitherCompilationUnit,
    overwrite: bool,
    force: bool,
    retry: int,
    include_test: bool,
) -> None:
    logging_file: str | None
    if slither.codex_log:
        logging_file = str(uuid.uuid4())
    else:
        logging_file = None

    for scope in compilation_unit.scopes.values():
        if not include_test and (
            ".t.sol" in scope.filename.absolute
            or "mock" in scope.filename.absolute.lower()
            or "test" in scope.filename.absolute.lower()
        ):
            continue

        functions_target: list[Function] = []

        for contract in scope.contracts.values():
            functions_target += contract.functions_declared

        functions_target += list(scope.functions)

        all_patches: dict = {}

        for function in functions_target:
            overwrite = _handle_function(
                function, client, overwrite, all_patches, logging_file, slither, retry, force
            )

        if "patches" not in all_patches:
            continue
        for file in all_patches["patches"]:
            original_txt = compilation_unit.core.source_code[file].encode("utf8")
            patched_txt = original_txt

            patches = all_patches["patches"][file]
            offset = 0
            patches.sort(key=lambda x: x["start"])

            for patch in patches:
                patched_txt, offset = apply_patch(patched_txt, patch, offset)

            if overwrite:
                with open(file, "w", encoding="utf8") as f:
                    f.write(patched_txt.decode("utf8"))
            else:
                diff = create_diff(compilation_unit, original_txt, patched_txt, file)
                with open(f"{file}.patch", "w", encoding="utf8") as f:
                    f.write(diff)


def main() -> None:
    args = parse_args()

    try:
        from openai import OpenAI
    except ImportError as exc:
        raise SystemExit("Install the OpenAI SDK with 'pip install openai'.") from exc
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY to generate NatSpec documentation.")

    logger.info(
        "NatSpec generation is experimental. Review the generated comments before committing them."
    )
    logger.info(
        "See the OpenAI Services Agreement at https://openai.com/policies/services-agreement/"
    )
    slither = Slither(args.project, **vars(args))

    with OpenAI(organization=slither.codex_organization) as client:
        for compilation_unit in slither.compilation_units:
            _handle_compilation_unit(
                slither,
                client,
                compilation_unit,
                args.overwrite,
                args.force_answer_parsing,
                args.retry,
                args.include_tests,
            )


if __name__ == "__main__":
    main()
