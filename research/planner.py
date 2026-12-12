"""Choose the second glazing variant using the first completed comparison."""

import json

from ..energyplus.catalog import ModelError
from ..llm.client import open_model
from .contracts import GlazingVariant, StudyContract


def select_variant(contract: StudyContract, previous: dict, planner: dict) -> tuple[GlazingVariant, str]:
    current = previous["variant"]
    options = [variant for variant in contract.variants if variant.id != current["id"]]
    evidence = previous["comparison"]
    if planner["policy"] == "reference":
        if evidence["delta"] < 0:
            return min(options, key=lambda variant: variant.shgc), "第一轮超限度时降低，第二轮试验剩余方案中的最低 SHGC。"
        return max(options, key=lambda variant: variant.shgc), "第一轮超限度时未降低，第二轮试验剩余方案中的最高 SHGC。"

    request = {
        "scenario": contract.scenario, "zone": contract.zone, "threshold_c": contract.threshold_c,
        "metric_to_minimize": contract.metric, "first_variant": current,
        "first_result": evidence, "allowed_variants": [variant.model_dump() for variant in options],
    }
    instructions = (
        "You are selecting the second EnergyPlus glazing experiment. Only SHGC varies. "
        "Use the measured outcome of round 1 to choose one allowed variant. Explain the trade-off briefly. "
        'Return only a JSON object shaped like {"variant_id": "one of the supplied IDs", "reason": "explanation"}.'
    )
    with open_model(planner["profile"], model=planner["model"]) as client:
        reply = client.complete([{"role": "system", "content": instructions},
                                 {"role": "user", "content": json.dumps(request, ensure_ascii=False)}]).strip()
    if reply.startswith("```") and reply.endswith("```"):
        reply = reply.partition("\n")[2].removesuffix("```").strip()
    try:
        decision = json.loads(reply)
    except ValueError as error:
        raise ModelError("The planner did not return valid JSON.") from error
    if isinstance(decision, dict) and set(decision) == {"variant_id", "reason"}:
        reason = decision["reason"]
        if isinstance(reason, str) and 0 < len(reason.strip()) <= 1000:
            for variant in options:
                if decision["variant_id"] == variant.id:
                    return variant, reason.strip()
    raise ModelError("The planner must choose an unused variant from the study contract and give a reason.")
