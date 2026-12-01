import re
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from shutil import get_terminal_size
from typing import Any, Literal

from prettytable import PrettyTable
from prettytable.colortable import ColorTable, Themes

from slither.utils.colors import Colors

_Alignment = Literal["l", "c", "r"]


class MyPrettyTable:
    # Set while the printers run (table_options): the regex a cell of a kept row matches, and
    # whether the rows are sorted
    row_filter: re.Pattern[str] | None = None
    sort_rows: bool = False

    def __init__(
        self,
        field_names: list[str],
        pretty_align: bool = True,
        max_width: int | Literal["max"] | None = "max",  # Default value is "max"
    ):
        self._field_names = field_names
        self._rows: list[list[Any]] = []
        self._options: dict[str, list[tuple[str, _Alignment]]] = {}
        if pretty_align:
            self._options["set_alignment"] = []
            for field_name in field_names:
                self._options["set_alignment"] += [(field_name, "l")]
        else:
            self._options["set_alignment"] = []

        self.max_width: int | None = None
        if max_width == "max":
            # We use (0,0) as a fallback to detect if we are not attached to a terminal
            # In this case, we fall back to the default behavior (i.e. printing as much as possible)
            terminal_column = get_terminal_size((0, 0)).columns
            if terminal_column != 0:
                # We reduce slightly the max-width to take into account inconsistencies in terminals
                self.max_width = terminal_column - 3
        else:
            self.max_width = max_width

    def add_row(self, row: list[str | int | list[str]]) -> None:
        pattern = MyPrettyTable.row_filter
        if pattern is not None and not any(pattern.search(str(cell)) for cell in row):
            return
        self._rows.append(row)

    @property
    def rows(self) -> list[list[Any]]:
        """The rows, sorted when the printers are asked to"""
        if MyPrettyTable.sort_rows:
            return sorted(self._rows, key=lambda row: [str(cell) for cell in row])
        return self._rows

    def to_pretty_table(self) -> PrettyTable:
        if Colors.COLORIZATION_ENABLED:
            table = ColorTable(self._field_names, theme=Themes.OCEAN)
        else:
            table = PrettyTable(self._field_names)

        if self.max_width is not None:
            table.max_table_width = self.max_width

        for row in self.rows:
            table.add_row(row)
        if len(self._options["set_alignment"]):
            for column_header, value in self._options["set_alignment"]:
                table.align[column_header] = value
        return table

    def to_json(self) -> dict[str, Any]:
        return {"fields_names": self._field_names, "rows": self.rows}

    def __str__(self) -> str:
        return str(self.to_pretty_table())


@contextmanager
def table_options(row_filter: str | None, sort_rows: bool) -> Generator[None]:
    """Filter and sort the rows of the tables made while inside"""
    previous = (MyPrettyTable.row_filter, MyPrettyTable.sort_rows)
    MyPrettyTable.row_filter = None if row_filter is None else re.compile(row_filter)
    MyPrettyTable.sort_rows = sort_rows
    try:
        yield
    finally:
        MyPrettyTable.row_filter, MyPrettyTable.sort_rows = previous


# UTILITY FUNCTIONS


def make_pretty_table(
    headers: list[str],
    body: Mapping[str, Mapping[str, Any]],
    totals: bool = False,
    total_header: str = "TOTAL",
) -> MyPrettyTable:
    """
    Converts a dict to a MyPrettyTable.  Dict keys are the row headers.
    Args:
        headers: str[] of column names
        body: dict of row headers with a dict of the values
        totals: bool optional add Totals row
        total_header: str optional if totals is set to True this will override the default "TOTAL" header
    Returns:
        MyPrettyTable
    """
    table = MyPrettyTable(headers)
    for row in body:
        table_row = [row] + [body[row][key] for key in headers[1:]]
        table.add_row(table_row)
    if totals:
        table.add_row([total_header] + [sum(body[row][key] for row in body) for key in headers[1:]])
    return table
