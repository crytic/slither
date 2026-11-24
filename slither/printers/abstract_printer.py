import abc
from logging import Logger

from typing import TYPE_CHECKING, Any

from slither.utils import output
from slither.utils.output import SupportedOutput

if TYPE_CHECKING:
    from slither import Slither
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.source_mapping.source_mapping import Source, SourceMapping


class IncorrectPrinterInitialization(Exception):
    pass


def source_of(obj: "SourceMapping") -> "Source":
    """Return the source mapping of a parsed object.

    Every object printers iterate over (contracts, functions, nodes, variables, ...) gets its
    source mapping during parsing, so a missing one is an internal error.
    """
    if obj.source_mapping is None:
        raise ValueError(f"{obj} has no source mapping")
    return obj.source_mapping


class AbstractPrinter(metaclass=abc.ABCMeta):
    ARGUMENT = ""  # run the printer with slither.py --ARGUMENT
    HELP = ""  # help information

    WIKI = ""

    def __init__(
        self, compilation_unit: "SlitherCompilationUnit", slither: "Slither", logger: Logger | None
    ) -> None:
        self.compilation_unit = compilation_unit
        self.slither = slither
        self.contracts = compilation_unit.contracts
        self.filename = slither.filename
        self.logger = logger

        if not self.HELP:
            raise IncorrectPrinterInitialization(
                f"HELP is not initialized {self.__class__.__name__}"
            )

        if not self.ARGUMENT:
            raise IncorrectPrinterInitialization(
                f"ARGUMENT is not initialized {self.__class__.__name__}"
            )

        if not self.WIKI:
            raise IncorrectPrinterInitialization(
                f"WIKI is not initialized {self.__class__.__name__}"
            )

    def info(self, info: str) -> None:
        if self.logger:
            self.logger.info(info)

    def generate_output(
        self,
        info: str | list[str | SupportedOutput],
        additional_fields: dict[str, Any] | None = None,
    ) -> output.Output:
        if additional_fields is None:
            additional_fields = {}
        printer_output = output.Output(info, additional_fields)
        printer_output.data["printer"] = self.ARGUMENT

        return printer_output

    @abc.abstractmethod
    def output(self, filename: str) -> output.Output:
        pass
