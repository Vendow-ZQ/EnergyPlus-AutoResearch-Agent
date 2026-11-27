"""Shared terminal drawing helpers and the selection menu."""

import curses
import unicodedata
from contextlib import contextmanager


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
    height, width = screen.getmaxyx()
    if 0 <= row < height and column < width - 1:
        clipped = wrap_text(text, width - column - 1)[0]
        if clipped:
            screen.addstr(row, column, clipped, style)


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
) -> int | None:
    selected = active if active is not None else 0
    screen.timeout(-1)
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
                draw_line(screen, height - 2, f"↑↓ 选择   Enter {accept_label}   Esc 返回", curses.A_DIM)
            else:
                for row, line in enumerate(wrap_text(empty_message, max(1, width - 3)), start=2):
                    draw_line(screen, row, line)
                draw_line(screen, height - 2, "Enter 或 Esc 返回", curses.A_DIM)
            screen.refresh()

            try:
                key = screen.get_wch()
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
