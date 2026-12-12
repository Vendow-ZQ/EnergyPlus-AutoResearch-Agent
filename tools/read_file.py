"""Return a bounded excerpt from a model or candidate artifact."""

from hashlib import sha256

from ..energyplus.catalog import ModelError
from ..workspace import MAX_TEXT_BYTES, MAX_TOOL_OUTPUT, text_path


READ_FILE_TOOL = {
    "name": "read_file",
    "description": "Read a UTF-8 file page from models/ or workbench/. Continue with next_line and next_column. "
                   "Use format=raw and the returned sha256 to prepare a precise edit.",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "Relative path reported by the model, terminal, or run tools."},
        "start_line": {"type": "integer", "minimum": 1, "description": "First line to read, default 1."},
        "start_column": {"type": "integer", "minimum": 1, "description": "First character on start_line, default 1."},
        "max_lines": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Default 80."},
        "format": {"type": "string", "enum": ["numbered", "raw"], "description": "Default numbered. Raw preserves line endings."},
    }, "required": ["path"], "additionalProperties": False},
}


def read_file(values: dict) -> dict:
    path = text_path(values["path"])
    start = values.get("start_line", 1)
    end = start + values.get("max_lines", 80) - 1
    first_column = values.get("start_column", 1)
    raw_format = values.get("format") == "raw"
    excerpt: list[str] = []
    remaining = MAX_TOOL_OUTPUT
    next_line, next_column = start, first_column
    total_lines = total_bytes = 0
    digest = sha256()
    truncated = False
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            for total_lines, raw in enumerate(stream, 1):
                original = raw.encode("utf-8")
                total_bytes += len(original)
                if total_bytes > MAX_TEXT_BYTES:
                    raise ModelError("The file exceeds the text tool's 32 MiB limit.")
                digest.update(original)
                if truncated or not start <= total_lines <= end:
                    continue

                column = first_column if total_lines == start else 1
                source = raw if raw_format else raw.rstrip("\r\n")
                if column > len(source) + 1:
                    raise ModelError(f"Column {column} is beyond line {total_lines}.")
                label = "" if raw_format else f"{total_lines}: "
                separator = "\n" if excerpt and not raw_format else ""
                prefix = separator + label
                content = source[column - 1:]
                rendered = prefix + content
                size = len(rendered.encode("utf-8"))
                if size > remaining:
                    truncated = True
                    next_line, next_column = total_lines, column
                    if not excerpt:
                        width = remaining - len(prefix.encode("utf-8"))
                        chunk = content.encode("utf-8")[:width].decode("utf-8", errors="ignore")
                        excerpt.append(prefix + chunk)
                        next_column += len(chunk)
                    continue

                excerpt.append(rendered)
                remaining -= size
                next_line, next_column = total_lines + 1, 1
    except UnicodeDecodeError as error:
        raise ModelError("This text tool requires a UTF-8 file.") from error

    return {
        "path": values["path"], "text": "".join(excerpt), "total_lines": total_lines,
        "next_line": next_line if next_line <= total_lines else None,
        "next_column": next_column if next_line <= total_lines else None,
        "sha256": digest.hexdigest(), "truncated": truncated,
    }
