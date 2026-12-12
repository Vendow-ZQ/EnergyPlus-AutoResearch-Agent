"""Render assistant Markdown as styled rows for curses."""

import curses

from rich import box
from rich.console import Console, ConsoleOptions, RenderResult
from rich.markdown import Markdown, TableElement
from rich.style import Style
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from .terminal import StyledLine


class ChatTable(TableElement):
    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        if self.header is None or self.header.row is None:
            return
        headers = [cell.content for cell in self.header.row.cells]
        rows = self.body.rows if self.body is not None else []
        # Borders and padding take three cells per column, even before any text.
        if 5 * len(headers) + 1 > options.max_width:
            for row in rows:
                for header, cell in zip(headers, row.cells):
                    field = Text.assemble((header.plain, "bold"), "  ", cell.content)
                    yield field
                yield Text()
            if not rows:
                yield Text("  ").join(headers)
            return

        table = Table(box=box.SQUARE, show_lines=True)
        for header in headers:
            table.add_column(header, overflow="fold")
        for row in rows:
            table.add_row(*(cell.content for cell in row.cells))
        yield table


class ChatMarkdown(Markdown):
    elements = {**Markdown.elements, "table_open": ChatTable}

    def __init__(self, text: str):
        super().__init__(text, hyperlinks=False)
        # Preserve the line breaks the model uses between labels and prose.
        for token in self.parsed:
            for child in token.children or ():
                if child.type == "softbreak":
                    child.type = "hardbreak"


CONSOLE = Console(color_system=None, theme=Theme({"markdown.code": "reverse"}))


def curses_style(style: Style | None) -> int:
    if style is None:
        return 0
    italic = getattr(curses, "A_ITALIC", curses.A_UNDERLINE)
    return (
        (curses.A_BOLD if style.bold else 0)
        | (curses.A_DIM if style.dim else 0)
        | (italic if style.italic else 0)
        | (curses.A_UNDERLINE if style.underline else 0)
        | (curses.A_REVERSE if style.reverse else 0)
    )


def render_markdown(text: str, width: int) -> tuple[StyledLine, ...]:
    lines = CONSOLE.render_lines(ChatMarkdown(text), CONSOLE.options.update_width(width), pad=False)
    return tuple(tuple((segment.text, curses_style(segment.style)) for segment in line) for line in lines)
