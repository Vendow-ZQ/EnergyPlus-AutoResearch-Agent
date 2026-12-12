"""Serializable candidate shared by the batch, planner, and builder."""

from hashlib import sha256


def candidate(kind, target, name, value, baseline, unit):
    digest = sha256(f"{kind}:{target['object_id']}:{value}".encode()).hexdigest()[:14]
    return {"id": f"{kind}-{digest}", "type": kind, "target": target,
            "parameter": {"name": name, "value": value, "baseline": baseline, "unit": unit}}
