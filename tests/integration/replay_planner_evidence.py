"""Preview decision inputs on a fixed historical prefix, fully offline. No model call or solve."""

import argparse
import json

from agent.research.outage_study import OutageDriver, completed_rounds
from agent.research.store import study_path


class Captured(Exception):
    """Stop before dispatch."""


class PreviewDriver(OutageDriver):
    def tool(self, name, function, values, **kwargs):
        if name != "design_experiment":
            raise RuntimeError(name)
        return function(values, **kwargs)

    def ask(self, title, instructions, evidence):
        self.evidence = evidence
        raise Captured

    def preview(self, version):
        self.frozen["planner_evidence_version"] = version
        try:
            self.plan_frozen_option()
        except Captured:
            return self.evidence
        raise RuntimeError("No planning request captured.")


def preview(study_id, after):
    driver = PreviewDriver(study_path(study_id))
    prefix = completed_rounds(driver.state)[:after]
    if not 0 < after == len(prefix) or driver.planner["policy"] != "model":
        raise ValueError("Choose an available prefix of a model-planned batch.")
    if [r["round"] for r in prefix] != list(range(1, after + 1)) or any(r.get("replay_of") for r in prefix):
        raise ValueError("Choose a continuous prefix of independent completed trials.")
    driver.state = {"planner": driver.planner, "study_id": study_id, "phase": "planning",
                    "baseline": driver.state["baseline"], "rounds": prefix}
    before, after_input, compact = driver.preview(1), driver.preview(2), driver.preview(3)
    guided = driver.preview(4)
    driver.settings.feedback = "masked"
    masked = driver.preview(4)
    if "design" in masked or "prior_experiments" in masked:
        raise ValueError("Guidance leaked into masked history.")
    if any(set(row) != {"round","measure_type","option_id","parameter"} for row in masked["history"]):
        raise ValueError("Outcome leaked into masked history.")
    if any(compact["candidates"] != other["candidates"] for other in [masked, after_input, guided]):
        raise ValueError("Choice set changed.")
    for key in ("model", "zones", "baseline_run", "baseline_metrics"):
        if before[key] != after_input[key]:
            raise ValueError(f"Changed {key}")
    if [item["choices"] for item in before["candidates"]] != [item["choices"] for item in after_input["candidates"]]:
        raise ValueError("Candidate choices changed.")
    for old, new in zip(before["history"], after_input["history"], strict=True):
        if any(old[key] != new[key] for key in ("round", "evaluation", "option_id")):
            raise ValueError("Historical references changed.")
    return {"study_id": study_id, "history": [r["round"] for r in after_input["history"]],
            "evidence_chars": {name: len(json.dumps(evidence, ensure_ascii=False, separators=(",", ":")))
                               for name, evidence in (("original", before), ("revised", after_input), ("v3", compact), ("v4", guided), ("masked", masked))},
            "old_options": before["candidates"], "new_options": after_input["candidates"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study_id")
    parser.add_argument("--after", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(preview(args.study_id, args.after), ensure_ascii=False, indent=2))
