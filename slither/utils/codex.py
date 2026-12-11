from argparse import ArgumentParser
from pathlib import Path

from slither.utils.command_line import defaults_flag_in_config


def init_parser(parser: ArgumentParser, always_enable_codex: bool = False) -> None:
    """Add OpenAI options. Omit the enable flag when the tool always uses OpenAI."""
    group_codex = parser.add_argument_group("OpenAI documentation generation")

    if not always_enable_codex:
        group_codex.add_argument(
            "--codex",
            help="Enable OpenAI features using the key in OPENAI_API_KEY.",
            action="store_true",
            default=defaults_flag_in_config["codex"],
        )

    group_codex.add_argument(
        "--codex-log",
        help="Save prompts and responses in the crytic_export/codex directory.",
        action="store_true",
        default=False,
    )

    group_codex.add_argument(
        "--codex-contracts",
        help="Currently unused. The documentation generator processes all eligible contracts.",
        action="store",
        default=defaults_flag_in_config["codex_contracts"],
    )

    group_codex.add_argument(
        "--codex-model",
        help="OpenAI model to use (default: %(default)s).",
        action="store",
        default=defaults_flag_in_config["codex_model"],
    )

    group_codex.add_argument(
        "--codex-temperature",
        help="Initial sampling temperature (default: %(default)s).",
        type=float,
        default=defaults_flag_in_config["codex_temperature"],
    )

    group_codex.add_argument(
        "--codex-max-tokens",
        help="Maximum output tokens per response (default: %(default)s).",
        type=int,
        default=defaults_flag_in_config["codex_max_tokens"],
    )

    group_codex.add_argument(
        "--codex-organization",
        help="OpenAI organization ID to use for API requests.",
        action="store",
        default=None,
    )


def log_codex(filename: str, prompt: str) -> None:
    """Append a prompt or response to the log in crytic_export/codex/."""

    Path("crytic_export/codex").mkdir(parents=True, exist_ok=True)

    with open(Path("crytic_export/codex", filename), "a", encoding="utf8") as file:
        file.write(prompt)
        file.write("\n")
