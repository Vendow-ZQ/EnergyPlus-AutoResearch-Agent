"""Resolve all persisted EnergyPlus result layouts to one simulation-case contract."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from ..workspace import display_path, workspace_path
from .catalog import ModelError, read_json, valid_id
from .run_state import experiment_folder, experiment_status, openstudio_run_folder, read_run_status


COMPARISON_SETTINGS = ("weather_sha256", "solver_sha256", "adapter_sha256", "measure_sha256",
                       "scenario", "zones", "outage_date", "start_hour")
DEFAULT_OUTAGE_HOURS = 24
ANNUAL_TIMESTEPS_PER_HOUR = 1
OUTAGE_LENGTHS = (DEFAULT_OUTAGE_HOURS, 48, 72, 168)
RECOVERY_HOURS = 72


@dataclass(frozen=True)
class SimulationResult:
    candidate_id: str
    run_id: str
    source: str
    job_folder: Path
    case_folder: Path
    state: dict
    job_status: str
    settings: dict
    role: str | None = None
    baseline: dict | None = None
    baseline_sha256: str | None = None
    model_sha256: str | None = None
    plan: dict | None = None
    measure_numbers: list[int] | None = None
    audit: dict | None = None
    paired_id: str | None = None
    expected_idf_sha256: str | None = None

    @property
    def reference(self) -> dict:
        ref = {"candidate_id": self.candidate_id, "run_id": self.run_id, "source": self.source}
        if self.source == "paired" and self.role is not None:
            ref["case"] = self.role
        return ref

    @property
    def scenario(self) -> str | None:
        return self.settings.get("scenario")

    @property
    def zones(self) -> list[str]:
        return self.settings.get("zones") or []

    @property
    def comparison_settings(self) -> dict:
        fields = {key: self.settings.get(key) for key in COMPARISON_SETTINGS}
        if "annual_timesteps_per_hour" in self.settings:
            fields["annual_timesteps_per_hour"] = self.settings["annual_timesteps_per_hour"]
        if self.settings.get("outage_hours", DEFAULT_OUTAGE_HOURS) != DEFAULT_OUTAGE_HOURS:
            fields["outage_hours"] = self.settings["outage_hours"]
        if self.settings.get("shadow"):
            fields["shadow"] = self.settings["shadow"]
        if self.settings.get("diagnostic_outputs"):
            fields.update({key: self.settings[key] for key in ("diagnostic_outputs", "diagnostic_sha256")})
        if self.paired_id is not None:
            fields["paired_id"] = self.paired_id
        return fields

    def artifact_paths(self) -> tuple[Path, Path]:
        status = self.job_status if self.job_status != "completed" else self.state["status"]
        if status != "completed":
            raise ModelError(f"Simulation {self.run_id} is {status}. Select a completed solver run.")
        paths = []
        for name in ("eplusout.sql", "in.idf"):
            saved = self.state.get("files", {}).get(name)
            expected = self.case_folder / "simulation" / name
            if not saved or workspace_path(saved) != expected or not expected.is_file():
                raise ModelError(f"Simulation {self.run_id} has no valid {name} in its output directory.")
            paths.append(expected)
        return paths[0], paths[1]

    def evidence_path(self, category: str, identifier: str) -> Path:
        if not valid_id(identifier):
            raise ModelError(f"Provide a valid record ID for {category}.")
        return workspace_path(display_path(self.case_folder / category / f"{identifier}.json"))

    def outage_window(self) -> tuple[datetime, datetime, datetime]:
        if self.scenario not in {"outage", "normal_control"} or not self.audit:
            raise ModelError("HI/SET requires a completed, audited outage or matched-control scenario with event dates.")
        return outage_window(self.settings)


def outage_window(settings: dict) -> tuple[datetime, datetime, datetime]:
    t0 = datetime.combine(date.fromisoformat(settings["outage_date"]), time(settings["start_hour"]))
    t1 = t0 + timedelta(hours=settings.get("outage_hours", DEFAULT_OUTAGE_HOURS))
    return t0, t1, t1 + timedelta(hours=RECOVERY_HOURS)


def load_simulation_result(reference: dict, *, job_only: bool = False) -> SimulationResult:
    candidate_id, run_id = reference["candidate_id"], reference["run_id"]
    source = reference.get("source")
    choices = []
    if source in (None, "openstudio"):
        folder = openstudio_run_folder(candidate_id, run_id)
        if (folder / "result.json").is_file():
            choices.append(("openstudio", folder, {}))
    if source != "openstudio":
        folder = experiment_folder(candidate_id, run_id)
        if (folder / "experiment.json").is_file() and (folder / "result.json").is_file():
            spec = read_json(folder / "experiment.json")
            kind = {None: "paired", "scenario": "scenario", "retrofit_evaluation": "evaluation"}.get(spec.get("kind"))
            if kind and source in (None, kind) and (job_only or kind != "evaluation"):
                choices.append((kind, folder, spec))
    if not choices:
        raise ModelError(f"No matching solver run {candidate_id}/{run_id}. Check its ID and source.")
    if len(choices) != 1:
        raise ModelError(f"The run ID {run_id} is ambiguous. Specify source=openstudio, scenario or paired.")
    kind, folder, spec = choices[0]
    case = reference.get("case")
    if kind == "openstudio":
        if case is not None:
            raise ModelError("An OpenStudio run is one case. Omit case.")
        state = read_run_status(folder)
        return SimulationResult(candidate_id, run_id, kind, folder, folder, state, state["status"], {},
                                baseline=state.get("baseline"))
    state = experiment_status(candidate_id, run_id)
    model = spec.get("model", {})
    if kind == "evaluation" or (job_only and kind == "paired" and case is None):
        return SimulationResult(candidate_id, run_id, kind, folder, folder, state, state["status"], spec,
                                baseline=state.get("baseline"))
    if kind == "scenario":
        if case is not None and case != spec["case"]:
            raise ModelError(f"Scenario {run_id} is recorded as case={spec['case']}.")
        role = spec["case"]
        return SimulationResult(candidate_id, run_id, kind, folder, folder, state, state["status"],
                                spec, role, model.get("baseline"), spec.get("baseline_sha256"),
                                spec.get("model_sha256"), model.get("plan") if role == "candidate" else None,
                                model.get("measure_numbers") if role == "candidate" else None, state.get("audit"))

    if case not in {"baseline", "candidate"}:
        raise ModelError("A paired run has two cases. Specify case=baseline or case=candidate.")
    case_dir = workspace_path(display_path(folder / case))
    case_state = state.get("cases", {}).get(case, {"status": "not_started"})
    inputs = state.get("inputs", {}).get(case, {})
    solver = state.get("solver_inputs", {}).get(case, {})
    settings = {"weather_sha256": inputs.get("weather_sha256"), "measure_sha256": inputs.get("measure_files"),
                "zones": [spec["zone"].upper()] if spec.get("zone") else [],
                "temperature_threshold_c": spec.get("threshold_c")}
    return SimulationResult(candidate_id, run_id, kind, folder, case_dir, case_state, state["status"],
                            settings, role=case, baseline=model.get("baseline") or state.get("baseline"),
                            plan=model.get("plan") if case == "candidate" else None,
                            measure_numbers=model.get("measure_numbers") if case == "candidate" else None,
                            paired_id=display_path(folder), expected_idf_sha256=solver.get("sha256"))


def read_evidence_record(location: str, category: str) -> dict:
    path = workspace_path(location)
    parts = Path(display_path(path)).parts
    if (len(parts) not in {6, 7} or parts[0] != "workbench" or parts[2] not in {"runs", "experiments"}
            or parts[-2] != category or path.suffix != ".json" or not valid_id(path.stem)
            or (len(parts) == 7 and (parts[2] != "experiments" or parts[4] not in {"baseline", "candidate"}))):
        raise ModelError(f"Use a saved run's {category} record path.")
    record = read_json(path)
    identifier = "metrics_id" if category == "metrics" else "evaluation_id"
    if record.get(identifier) != path.stem:
        raise ModelError(f"The saved {category} record does not match its recorded ID.")
    return record
