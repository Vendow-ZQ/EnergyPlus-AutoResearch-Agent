"""Run a real Web research batch with deterministic window-then-roof planner responses."""

import json

from agent.energyplus.catalog import read_json
from agent.research.outage_catalog import inventory
from agent.research.outage_study import OutageDriver, create_batch
from agent.research.store import save_json, study_path
from agent.tests.integration.verify_taoyuan_roof import CASE, MODEL
from agent.workspace import display_path


class ReproduciblePlanner(OutageDriver):
    def ask(self, title, instructions, evidence):
        if title == "评价与反思":
            return "已取得实际物理输出及对照指标。"
        history = evidence["history"]
        if len(history) == 1:
            prior = history[-1]
            if (prior["measure_type"] != "window_glazing" or not prior["metrics"]
                    or not prior["diagnostics"] or "delta" not in prior):
                raise RuntimeError("Round 2 did not receive the first round's results.")
            if "window_glazing" not in {group["type"] for group in evidence["candidates"]}:
                raise RuntimeError("The second decision must still have an alternative window option.")
        kind, name, value = (
            ("window_glazing", "全楼外窗", 0.35) if not history else
            ("roof_insulation", "全楼外露屋面", 0.075) if len(history) == 1 else
            ("window_glazing", "全楼外窗", 0.25)
        )
        choice = next(choice for group in evidence["candidates"]
                      if group["type"] == kind and group["target"]["name"] == name
                      for choice in group["choices"] if choice["value"] == value)
        save_json(self.folder / f"planner-input-{len(history) + 1}.json", evidence)
        return json.dumps({"candidate_id": choice["candidate_id"], "hypothesis": "断电 SET 超限度时下降",
                           "reason": f"检验 {kind} 的传热路径和已观察到的热暴露。",
                           "expected_delta": 1.0}, ensure_ascii=False)


def main():
    rows, _ = inventory()
    model = next(row for row in rows if all(row[key] == value for key, value in MODEL.items()))
    batch_id = create_batch({**MODEL, "title": "B518 评价 · 整栋措施回归", "weather_id": model["weather_id"],
                             "zones": CASE["zones"], "outage_date": CASE["outage_date"], "resilience_index": "SET",
                             "max_rounds": 2})
    folder = study_path(batch_id)
    print(f"Batch evidence: {display_path(folder)}", flush=True)
    driver = ReproduciblePlanner(folder)
    driver.state["planner"] = {"policy": "model", "model": "deterministic-test-fixture"}
    driver.drive(prepare_only=True)
    driver.drive()
    state = read_json(folder / "state.json")
    if state["status"] != "completed" or [row["measure_type"] for row in state["rounds"]] != ["window_glazing", "roof_insulation"]:
        raise RuntimeError(state.get("error") or "The two-round batch did not finish.")
    for row, expected in zip(state["rounds"], (141, 29), strict=True):
        assert row["candidate"]["target"]["count"] == expected
        for view in ("osm", "actual_idf"):
            assert row["submitted_input"][view]["target_count"] == expected
            assert row["submitted_input"][view]["value"] == row["parameter"]["value"]
    assert state["rounds"][1]["based_on"] == [1]
    print(f"Verified: {display_path(folder / 'state.json')}", flush=True)


if __name__ == "__main__":
    main()
