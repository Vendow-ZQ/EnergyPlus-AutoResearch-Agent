"""Model-facing tool schemas and execution entry points."""


def nonempty(description: str) -> dict:
    return {"type": "string", "minLength": 1, "description": description}
