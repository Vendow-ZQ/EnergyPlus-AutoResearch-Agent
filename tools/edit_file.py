"""Expose exact candidate file editing to the language model."""

from ..file_editing import edit_file


REPLACEMENT_PARAMETERS = {"type": "object", "properties": {
    "old_text": {"type": "string", "description": "Exact nonempty original text, unique in the file."},
    "new_text": {"type": "string", "description": "Replacement text."},
}, "required": ["old_text", "new_text"], "additionalProperties": False}

EDIT_FILE_TOOL = {
    "name": "edit_file",
    "description": "Edit a candidate OSM, OSW, IDF or epJSON. Use edits to apply several non-overlapping replacements "
                   "together, or old_text and new_text for one. All matches are checked in the original before writing.",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "Existing model file under workbench/<candidate_id>/model/."},
        "old_text": {"type": "string", "description": "Exact nonempty text. Include enough context to match once."},
        "new_text": {"type": "string", "description": "Replacement in the same model format."},
        "edits": {"type": "array", "items": REPLACEMENT_PARAMETERS, "minItems": 1, "maxItems": 12,
                  "description": "Non-overlapping exact replacements in the original file."},
        "expected_sha256": {"type": "string", "description": "If set, match the sha256 returned by read_file before editing."},
        "dry_run": {"type": "boolean", "description": "Validate and preview the whole edit without writing."},
    }, "required": ["path"], "additionalProperties": False},
}
