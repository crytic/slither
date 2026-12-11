from argparse import ArgumentParser
from pathlib import Path

from slither.utils.command_line import defaults_flag_in_config


def init_parser(parser: ArgumentParser, always_enable_codex: bool = False) -> None:
    """
    Init the cli arg with codex features

    Args:
        parser:
        always_enable_codex (Optional(bool)): if true, --codex is not enabled

    Returns:

    """
    group_codex = parser.add_argument_group("OpenAI documentation generation")

    if not always_enable_codex:
        group_codex.add_argument(
            "--codex",
            help="Enable codex (require an OpenAI API Key)",
            action="store_true",
            default=defaults_flag_in_config["codex"],
        )

    group_codex.add_argument(
        "--codex-log",
        help="Log codex queries (in crytic_export/codex/)",
        action="store_true",
        default=False,
    )

    group_codex.add_argument(
        "--codex-contracts",
        help="Comma separated list of contracts to submit to OpenAI Codex",
        action="store",
        default=defaults_flag_in_config["codex_contracts"],
    )

    group_codex.add_argument(
        "--codex-model",
        help="OpenAI model to use (default: %(default)s)",
        action="store",
        default=defaults_flag_in_config["codex_model"],
    )

    group_codex.add_argument(
        "--codex-temperature",
        help="Sampling temperature (default: %(default)s)",
        type=float,
        default=defaults_flag_in_config["codex_temperature"],
    )

    group_codex.add_argument(
        "--codex-max-tokens",
        help="Maximum number of output tokens (default: %(default)s)",
        type=int,
        default=defaults_flag_in_config["codex_max_tokens"],
    )

    group_codex.add_argument(
        "--codex-organization",
        help="Codex organization",
        action="store",
        default=None,
    )


def log_codex(filename: str, prompt: str) -> None:
    """
    Log the prompt in crytic/export/codex/filename
    Append to the file

    Args:
        filename: filename to write to
        prompt: prompt to write

    Returns:
        None
    """

    Path("crytic_export/codex").mkdir(parents=True, exist_ok=True)

    with open(Path("crytic_export/codex", filename), "a", encoding="utf8") as file:
        file.write(prompt)
        file.write("\n")
