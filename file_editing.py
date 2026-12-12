"""Validate and apply exact, non-overlapping edits to candidate text files."""

from hashlib import sha256
from pathlib import Path

from .energyplus.catalog import ModelError
from .workspace import MAX_TEXT_BYTES, MODEL_SUFFIXES, atomic_text, candidate_lock, candidate_path, read_text, text_path


def original_line(text: str, index: int) -> int:
    return text.count("\n", 0, index) + text.count("\r", 0, index) - text.count("\r\n", 0, index) + 1


def uniform_line_ending(text: str) -> str:
    crlf, cr, lf = text.count("\r\n"), text.count("\r"), text.count("\n")
    if crlf and crlf == cr == lf:
        return "\r\n"
    if cr and not lf:
        return "\r"
    return ""


def prepare_replacements(before: str, edits: list[dict]) -> tuple[str, list[dict]]:
    ending = uniform_line_ending(before)
    replacements = []
    for number, edit in enumerate(edits, 1):
        old, new = edit["old_text"], edit["new_text"]
        if ending:
            old, new = (text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", ending) for text in (old, new))
        if not old or old == new:
            raise ModelError(f"Edit {number} needs nonempty original text and a different replacement.")
        start = before.find(old)
        if start == -1:
            raise ModelError(f"Edit {number} was not found. Search for its object name or handle and read the exact text.")
        second = before.find(old, start + 1)
        if second != -1:
            lines = (original_line(before, start), original_line(before, second))
            raise ModelError(f"Edit {number} is ambiguous at lines {lines[0]} and {lines[1]}. Include more context.")
        replacements.append((start, old, new))

    sections = []
    changes = []
    end = 0
    for start, old, new in sorted(replacements):
        if start < end:
            raise ModelError(f"Edits overlap at line {original_line(before, start)}. Merge them into one replacement.")
        sections.extend((before[end:start], new))
        end = start + len(old)
        old_bytes, new_bytes = old.encode("utf-8"), new.encode("utf-8")
        changes.append({"line": original_line(before, start),
                        "before": old_bytes[:300].decode("utf-8", errors="ignore"),
                        "after": new_bytes[:300].decode("utf-8", errors="ignore"),
                        "truncated": len(old_bytes) > 300 or len(new_bytes) > 300})
    sections.append(before[end:])
    return "".join(sections), changes


def edit_file(values: dict) -> dict:
    relative = Path(values["path"])
    parts = relative.parts
    if len(parts) < 4 or parts[0] != "workbench" or parts[2] != "model" or relative.suffix.lower() not in MODEL_SUFFIXES:
        raise ModelError("Edit an existing OSM, OSW, IDF or epJSON under workbench/<candidate_id>/model/.")
    candidate = candidate_path(parts[1])
    if not (candidate / "candidate.json").is_file():
        raise ModelError("Create the candidate before editing it.")
    single = {key: values[key] for key in ("old_text", "new_text") if key in values}
    edits = values.get("edits")
    if (edits is None and len(single) != 2) or (edits is not None and single):
        raise ModelError("Provide edits or both old_text and new_text.")
    dry_run = values.get("dry_run", False)

    with candidate_lock(candidate):
        path = text_path(values["path"])
        before = read_text(path)
        before_sha256 = sha256(before.encode("utf-8")).hexdigest()
        if "expected_sha256" in values and before_sha256 != values["expected_sha256"]:
            raise ModelError("The file changed since it was read. Read it again before editing.")
        after, changes = prepare_replacements(before, edits if edits is not None else [single])
        after_bytes = after.encode("utf-8")
        if len(after_bytes) > MAX_TEXT_BYTES:
            raise ModelError("The edited file would exceed the text tool's 32 MiB limit.")
        if not dry_run:
            atomic_text(path, after)

    return {
        "status": "preview" if dry_run else "edited", "path": values["path"], "line": changes[0]["line"],
        "changes": changes, "before_sha256": before_sha256, "after_sha256": sha256(after_bytes).hexdigest(),
    }
