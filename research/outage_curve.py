"""Load comparable thermal curves from the recorded outage simulations."""

from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..energyplus.catalog import ModelError, read_json
from ..energyplus.run_results import load_simulation_result
from ..metrics.energyplus_sql import open_outputs
from ..metrics.resilience import INTERVAL_MINUTES, THRESHOLDS, thermal_series
from ..metrics.retrofit_evaluation import comparison_runs
from .store import require_visible_study, study_path


@lru_cache(maxsize=32)
def read_curve(sql: Path, signature: tuple[int, ...], zones: tuple[str, ...],
               start: datetime, end: datetime, index: str) -> tuple[float, ...]:
    with open_outputs(sql) as connection:
        values = [series[index] for _, _, series in thermal_series(connection, zones, (start, end), index=index)]
    return tuple(np.stack(values).mean(axis=0).round(3).tolist())


def batch_outage_curve(study_id: str, round_number: int, zone: str, index: str) -> dict:
    if index not in {"SET", "air"}:
        raise ModelError("请选择 SET 或室内空气温度。")
    folder = study_path(study_id)
    require_visible_study(folder)
    state = read_json(folder / "state.json")
    if state["kind"] != "outage":
        raise ModelError("该批次没有断电仿真曲线。")
    baseline_ref = state.get("baseline", {}).get("run")
    if not baseline_ref:
        raise ModelError("断电基准曲线尚未就绪。")
    baseline = load_simulation_result(baseline_ref)
    start, restore, observation_end = baseline.outage_window()
    duration = restore - start
    window = (start - duration, min(restore + duration, observation_end))
    zone_keys = tuple(baseline.zones)
    if not zone_keys or (zone and zone not in zone_keys):
        raise ModelError("请选择该批次的评价热区。")
    zones = (zone,) if zone else zone_keys

    candidate = None
    if round_number:
        round_state = next((step for step in state["rounds"] if step["round"] == round_number), None)
        if round_state is None:
            raise ModelError("找不到该实验轮次。")
        if reference := round_state.get("run"):
            recorded = load_simulation_result(reference)
            if recorded.job_status == "completed":
                _, candidate = comparison_runs({"baseline": baseline_ref, "candidate": reference})
                if candidate.comparison_settings != baseline.comparison_settings or candidate.outage_window() != (start, restore, observation_end):
                    raise ModelError("候选和基准的仿真条件不同，无法对齐温度曲线。")

    def series(run):
        sql, _ = run.artifact_paths()
        stat = sql.stat()
        signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        return read_curve(sql, signature, zones, *window, index)

    return {"round": round_number if candidate else None, "index": index, "threshold_c": THRESHOLDS.get(index),
            "start_hour": (window[0] - start).total_seconds() / 3600,
            "restore_hour": duration.total_seconds() / 3600,
            "end_hour": (window[1] - start).total_seconds() / 3600,
            "interval_minutes": INTERVAL_MINUTES, "baseline": series(baseline),
            "candidate": series(candidate) if candidate else None}


def campaign_curve(study, identity, batch_id, run_id, zone, index):
    """Compare verified artifacts only with their own batch's same-fidelity control."""
    from .autoresearch.campaign import view
    from ..workspace import fingerprint, workspace_path

    require_visible_study(study_path(study))
    item = view(study, identity)
    batch = next((b for b in item.get("batches", []) if b["id"] == batch_id), None)
    if not batch or index not in {"air", "SET"}:
        raise ModelError("Unknown batch or temperature index.")
    verified = [t for r in batch["rounds"] for t in r["tasks"] if t["status"] == "verified"]
    task = next((t for t in verified if t["id"] == run_id), None)
    control = next((t for t in verified if not t["options"]), None)
    if not task or not control:
        raise ModelError("Waiting for verified control and run.")
    base = load_simulation_result(read_json(study_path(study)/"state.json")["baseline"]["run"])
    if zone and zone not in base.zones:
        raise ModelError("Unknown evaluation zone.")
    zones = (zone,) if zone else tuple(base.zones)
    start, restore, end = base.outage_window()
    duration = restore - start
    window = start - duration, min(restore + duration, end)

    def series(row):
        data = read_json(workspace_path(row["artifact"]))
        sql = workspace_path(data["folder"] + "/eplusout.sql")
        stat = sql.stat()
        signature = stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
        if (row["audit"]["interval_minutes"] != item["limits"]["minutes"]
                or fingerprint(sql) != data["outputs"]["eplusout.sql"]):
            raise ModelError("Simulation output does not match the verified run.")
        return read_curve(sql, signature, zones, *window, index)

    return dict(index=index, threshold_c=THRESHOLDS.get(index), interval_minutes=INTERVAL_MINUTES,
                start_hour=-duration.total_seconds()/3600, restore_hour=duration.total_seconds()/3600,
                end_hour=(window[1]-start).total_seconds()/3600, baseline=series(control),
                candidate=None if task is control else series(task))
