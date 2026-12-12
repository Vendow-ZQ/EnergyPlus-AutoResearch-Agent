"""Run inspection commands with fixed arguments in the model workspace."""

import subprocess
from io import StringIO
from itertools import islice
from tempfile import TemporaryFile

from ..energyplus.catalog import ModelError
from ..workspace import MAX_TOOL_OUTPUT, command_environment, display_path, read_text, text_path, workspace_path


RUN_TERMINAL_TOOL = {
    "name": "run_terminal",
    "description": "Run pwd, ls, or literal search in models/ or workbench/. Use rg with context_lines to locate "
                   "model objects by name or handle before editing. Search works without an installed rg binary.",
    "parameters": {"type": "object", "properties": {
        "command": {"type": "string", "enum": ["pwd", "ls", "rg"], "description": "Inspection command."},
        "path": {"type": "string", "description": "A workspace directory for pwd/ls, or a text file for rg."},
        "search": {"type": "string", "description": "Literal text to find with rg."},
        "context_lines": {"type": "integer", "minimum": 0, "maximum": 12,
                          "description": "Lines before and after each match. Default 0."},
        "start_line": {"type": "integer", "minimum": 1, "description": "For rg, continue at next_line from an earlier page."},
        "max_matches": {"type": "integer", "minimum": 1, "maximum": 100, "description": "For rg, default 20."},
    }, "required": ["command", "path"], "additionalProperties": False},
}


def search_text(values: dict) -> dict:
    needle = values.get("search", "")
    if not needle or any(character in needle for character in "\x00\r\n"):
        raise ModelError("Provide a nonempty, single-line literal search string for rg.")
    path = text_path(values["path"])
    lines = [line.rstrip("\n") for line in StringIO(read_text(path), newline=None)]
    first = values.get("start_line", 1) - 1
    limit = values.get("max_matches", 20)
    hits = islice((index for index in range(first, len(lines)) if needle in lines[index]), limit + 1)
    context = values.get("context_lines", 0)
    excerpt = {}
    matches = []
    remaining = MAX_TOOL_OUTPUT
    next_line = None
    lines_truncated = False
    for hit in hits:
        if len(matches) == limit:
            next_line = hit + 1
            break
        new_lines = {}
        clipped = False
        for index in range(max(0, hit - context), min(len(lines), hit + context + 1)):
            if index in excerpt:
                continue
            encoded = lines[index].encode("utf-8")
            line = encoded[:400].decode("utf-8", errors="ignore")
            if len(encoded) > 400:
                clipped = True
                line += "…"
            new_lines[index] = f"{index + 1}:{line}"
        size = sum(len(line.encode("utf-8")) + 1 for line in new_lines.values())
        if size > remaining:
            next_line = hit + 1
            break
        excerpt.update(new_lines)
        remaining -= size
        lines_truncated |= clipped
        matches.append({"line": hit + 1, "column": lines[hit].index(needle) + 1})
    return {
        "command": "rg", "cwd": display_path(path.parent), "path": display_path(path), "exit_code": 0 if matches else 1,
        "output": "\n".join(excerpt[index] for index in sorted(excerpt)), "matches": matches,
        "match_lines": [match["line"] for match in matches], "next_line": next_line,
        "truncated": next_line is not None or lines_truncated, "lines_truncated": lines_truncated,
    }


def run_terminal(values: dict) -> dict:
    command = values["command"]
    if command == "rg":
        return search_text(values)
    cwd = workspace_path(values["path"])
    if not cwd.is_dir():
        raise ModelError("Choose a workspace directory for pwd or ls.")
    argv = ["ls", "-1"] if command == "ls" else ["pwd"]

    with TemporaryFile() as stream:
        process = subprocess.run(argv, shell=False, cwd=cwd, env=command_environment(), timeout=15,
                                 stdout=stream, stderr=subprocess.STDOUT, check=False)
        stream.seek(0)
        output = stream.read(MAX_TOOL_OUTPUT + 1)
    result = {"command": command, "cwd": display_path(cwd), "exit_code": process.returncode,
              "output": output[:MAX_TOOL_OUTPUT].decode(errors="replace"), "truncated": len(output) > MAX_TOOL_OUTPUT}
    if process.returncode:
        result["error"] = f"{command} exited with code {process.returncode}."
    return result
