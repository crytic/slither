import abc
from logging import Logger

from typing import TYPE_CHECKING, Any

from slither.utils import output
from slither.utils.output import SupportedOutput

if TYPE_CHECKING:
    from slither import Slither
    from slither.analyses.manager import Analysis
    from slither.core.compilation_unit import SlitherCompilationUnit


class IncorrectPrinterInitialization(Exception):
    pass


class AbstractPrinter(metaclass=abc.ABCMeta):
    ARGUMENT = ""  # run the printer with slither.py --ARGUMENT
    HELP = ""  # help information

    WIKI = ""

    # The printer reads the compiler's bytecode or source maps: Slither then asks crytic-compile
    # for a full build instead of an AST-only one
    NEEDS_BYTECODE = False

    # The analyses the printer uses (slither.analyses.manager): they run before it, timed
    # apart. One left out still runs, on first use.
    ANALYSES: tuple["Analysis[Any]", ...] = ()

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
