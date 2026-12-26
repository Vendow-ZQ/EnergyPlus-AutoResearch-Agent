"""Run a single whole-building balcony shade comparison in the registered Liyuan model."""

import json

from agent.energyplus.catalog import read_json
from agent.research.outage_catalog import inventory
from agent.research.outage_study import OutageDriver, create_batch
from agent.research.store import study_path
from agent.workspace import display_path


class BalconyPlanner(OutageDriver):
    def ask(self, title, instructions, evidence):
        if title == "评价与反思":
            return "以实际遮阳范围、太阳暴露和断电指标为准。"
        group = next(row for row in evidence["candidates"] if row["type"] == "balcony_shading")
        choice = group["choices"][-1]
        assert group["target"]["count"] == 28 and group["target"]["represented_count"] == 172
        return json.dumps({"candidate_id": choice["candidate_id"], "hypothesis": "延伸全部阳台的遮阳后，评价区 SET 超限度时下降。",
                           "reason": "验证同一遮阳深度应用于全楼阳台的影响。", "expected_delta": 1.0}, ensure_ascii=False)


def main():
    models, _ = inventory()
    model = next(row for row in models if row["model_id"] == "liyuan_2_tower")
    identifier = create_batch({**{key: model[key] for key in ("model_id", "revision", "weather_id")},
                               "zones": ["TZ_F09_R01"], "outage_date": "2023-07-26", "max_rounds": 1,
                               "resilience_index": "SET"})
    folder = study_path(identifier)
    print(f"Batch evidence: {display_path(folder)}", flush=True)
    driver = BalconyPlanner(folder)
    driver.state["planner"] = {"policy": "model", "model": "deterministic-balcony-fixture"}
    driver.drive(prepare_only=True)
    driver.drive()
    state = read_json(folder / "state.json")
    if state["status"] != "completed":
        raise RuntimeError(state.get("error") or "The whole-building balcony batch did not complete.")
    result = state["rounds"][0]["submitted_input"]
    for view in ("osm", "actual_idf"):
        assert result[view]["target_count"] == 28
        assert result[view]["represented_count"] == 172
        assert result[view]["value"] == 1.8
    print(f"Verified: {display_path(folder / 'state.json')}")


if __name__ == "__main__":
    main()
