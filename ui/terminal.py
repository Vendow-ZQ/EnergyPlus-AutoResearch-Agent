"""Shared terminal drawing helpers and the selection menu."""

import curses
import unicodedata
from collections.abc import Callable
from contextlib import contextmanager


StyledLine = tuple[tuple[str, int], ...]


def cell_width(character: str) -> int:
    if unicodedata.combining(character):
        return 0
    return 2 if unicodedata.east_asian_width(character) in ("W", "F") else 1


def wrap_text(text: str, width: int) -> list[str]:
    rows = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n"):
        row = []
        used = 0
        for character in line:
            if not character.isprintable():
                continue
            cells = cell_width(character)
            if used + cells > width:
                rows.append("".join(row))
                row = []
                used = 0
            row.append(character)
            used += cells
        rows.append("".join(row))
    return rows


def draw_line(screen, row: int, text: str, style: int = 0, column: int = 2) -> None:
    draw_styled_line(screen, row, ((text, style),), column)


def draw_styled_line(screen, row: int, spans: StyledLine, column: int = 2) -> None:
    height, width = screen.getmaxyx()
    if not 0 <= row < height:
        return
    for text, style in spans:
        if column >= width - 1:
            break
        clipped, *overflow = wrap_text(text, width - column - 1)
        if clipped:
            screen.addstr(row, column, clipped, style)
            column += sum(map(cell_width, clipped))
        if overflow:
            break


@contextmanager
def hidden_cursor():
    try:
        previous_cursor = curses.curs_set(0)
    except curses.error:
        previous_cursor = None
    try:
        yield
    finally:
        if previous_cursor is not None:
            curses.curs_set(previous_cursor)


def select_item(
    screen,
    title: str,
    items: list[tuple[str, str]],
    empty_message: str,
    *,
    active: int | None = None,
    accept_label: str = "打开",
    on_delete: Callable[[int], bool] | None = None,
    read_key: Callable[[], str | int] | None = None,
) -> int | None:
    selected = active if active is not None else 0
    if read_key is None:
        screen.timeout(-1)
        read_key = screen.get_wch
    with hidden_cursor():
        while True:
            height, width = screen.getmaxyx()
            page = max(1, height - 6)
            screen.erase()
            draw_line(screen, 0, title, curses.A_BOLD)
            offset = max(0, min(selected - page + 1, len(items) - page))
            for index, (label, _) in enumerate(items[offset : offset + page], start=offset):
                marker = "* " if index == active else "  "
                style = curses.A_REVERSE if index == selected else 0
                draw_line(screen, 2 + index - offset, marker + label, style)
            if items:
                draw_line(screen, height - 3, items[selected][1], curses.A_DIM)
                hint = f"↑↓  Enter {accept_label}  d 删除  Esc" if on_delete else f"↑↓ 选择   Enter {accept_label}   Esc 返回"
                draw_line(screen, height - 2, hint, curses.A_DIM)
            else:
                for row, line in enumerate(wrap_text(empty_message, max(1, width - 3)), start=2):
                    draw_line(screen, row, line)
                draw_line(screen, height - 2, "Enter 或 Esc 返回", curses.A_DIM)
            screen.refresh()

            try:
                key = read_key()
            except curses.error:
                continue
            if key in ("\x1b", "\x04"):
                return None
            if key == "\x03":
                raise KeyboardInterrupt
            if key in ("\r", "\n", curses.KEY_ENTER):
                return selected if items else None
            if items:
                if key in (curses.KEY_UP, curses.KEY_PPAGE):
                    selected = max(0, selected - (page if key == curses.KEY_PPAGE else 1))
                elif key in (curses.KEY_DOWN, curses.KEY_NPAGE):
                    selected = min(len(items) - 1, selected + (page if key == curses.KEY_NPAGE else 1))
                elif key in ("d", "D") and on_delete is not None and on_delete(selected):
                    items.pop(selected)
                    if active == selected:
                        active = None
                    elif active is not None and active > selected:
                        active -= 1
                    selected = min(selected, max(0, len(items) - 1))
