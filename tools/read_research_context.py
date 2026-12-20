"""Explicit read-only retrospective queries. No imports into a running study."""
from ..energyplus.catalog import ModelError, valid_id


CONTEXT_TOOL = {
    "name": "read_research_context",
    "description": "Audit completed whole-building outage studies for a retrospective comparison. "
                   "Use study_id to restrict scope. Never pool groups, equate replays with independent evidence, "
                   "or infer annual savings from outage scores. Omit details for a dose-response summary.",
    "parameters": {"type":"object", "properties":{
        "study_id":{"type":"string","minLength":1,"maxLength":128},
        "details":{"type":"boolean"}, "offset":{"type":"integer","minimum":0},
        "limit":{"type":"integer","minimum":1,"maximum":10}
    }, "required":[], "additionalProperties":False}
}


def read_research_context(values):
    from ..research.evidence import ledger
    sid = values.get("study_id")
    if sid is not None and not valid_id(sid):
        raise ModelError("Invalid study ID.")
    data = ledger(sid)
    start, limit = values.get("offset", 0), values.get("limit", 4)
    groups = data["groups"]
    for group in groups:
        rows = group.pop("observations")
        group["sources"] = [{k:r[k] for k in ("batch","round","id","delta","regressions","limited","replay_of")}
                            for r in rows]
        if values.get("details"):
            if not sid:
                raise ModelError("Specify a study_id for detailed round evidence.")
            group["observations"] = rows[start:start+limit]
            group["total_rounds"] = len(rows)
    return {"groups": groups if values.get("details") else groups[start:start+limit],
            "total_groups":len(groups), "excluded":len(data["skipped"]), "invalid_archives":len(data["invalid_archives"])}
