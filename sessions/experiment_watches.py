"""Deliver background experiment results to the chat that submitted them."""

import json
from pathlib import Path

from ..energyplus.catalog import valid_id
from ..energyplus.run_state import experiment_status
from ..experiment_hooks import wake_experiment_listeners
from ..workspace import atomic_text
from .store import (
    SESSION_ROOT, experiment_watch_path, profile_directories, profile_directory, read_session,
    save_notifications, session_lock,
)
from .transcript import Transcript


ACTIVE = {"preparing", "queued", "running"}
FINAL = {"completed", "failed", "timed_out", "interrupted"}
Experiment = tuple[str, str]


def notification_id(experiment: Experiment) -> str:
    return f"energyplus:{experiment[0]}:{experiment[1]}"


def read_watches(path: Path) -> tuple[str | None, set[Experiment]]:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, set()
    session_id = record["session_id"]
    if not isinstance(session_id, str) or experiment_watch_path(path.parent.parent, session_id) != path:
        raise ValueError("Invalid experiment watch session.")
    return session_id, {(candidate, experiment) for candidate, experiment in record["experiments"]
                        if valid_id(candidate) and valid_id(experiment)}


def write_watches(path: Path, session_id: str, references: set[Experiment]) -> None:
    if not references:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_text(path, json.dumps({"session_id": session_id, "experiments": sorted(references)}, ensure_ascii=False))


def watch_experiments(directory: Path, transcript: Transcript, references: set[Experiment]) -> None:
    """Record accepted jobs while the caller holds the session lock."""
    new = {ref for ref in references if notification_id(ref) not in transcript.notifications}
    if new:
        path = experiment_watch_path(directory, transcript.session_id)
        _, current = read_watches(path)
        if new - current:
            write_watches(path, transcript.session_id, current | new)


def historical_experiments(transcript: Transcript) -> set[Experiment]:
    """Find older submissions that were still in flight when the agent replied."""
    submitted, finished = set(), set()
    for events in transcript.activity.values():
        action = None
        for event in events:
            if event["kind"] == "plan":
                tool, _, arguments = event["text"].partition(" ")
                action = None
                if tool in {"run_energyplus_experiment", "run_experiment_simulation", "evaluate_retrofit"}:
                    try:
                        values = json.loads(arguments)
                        action = values.get("action") if isinstance(values, dict) else None
                        if action == "when_ready":
                            action = "submit"
                    except ValueError:
                        pass
            elif action in ("submit", "status") and event["kind"] == "observe":
                try:
                    result = json.loads(event["text"])
                except ValueError:
                    continue
                if isinstance(result, dict):
                    candidate, experiment, status = (result.get(key) for key in ("candidate_id", "experiment_id", "status"))
                    if valid_id(candidate) and valid_id(experiment):
                        if status in FINAL:
                            finished.add((candidate, experiment))
                        elif action == "submit" and status in ACTIVE:
                            submitted.add((candidate, experiment))
                action = None
    return submitted - finished


def restore_session_experiments(session_id: str, root: Path, *, profile: str) -> None:
    directory = profile_directory(root, profile)
    try:
        with session_lock(directory, session_id, blocking=False):
            transcript = read_session(directory, session_id)
            watch_experiments(directory, transcript, historical_experiments(transcript))
    except BlockingIOError:
        pass


def format_experiment_result(ref: Experiment, result: dict) -> str:
    labels = {"completed": "完成", "failed": "失败", "timed_out": "超时", "interrupted": "中断",
              "not_started": "未开始", "running": "运行中", "preparing": "准备中", "queued": "排队中"}
    case_labels = {"baseline": "基线", "candidate": "候选"}
    status = result["status"]
    lines = [f"### EnergyPlus 实验{labels[status]}", "", f"实验 `{ref[1]}` · 候选 `{ref[0]}`"]
    if scenario := result.get("scenario"):
        scenario_label = {"outage": "24 小时断电", "normal_control": "正常供电对照", "annual": "全年运行"}
        lines.extend(("", f"{scenario_label[scenario]} · {case_labels[result['case']]}"))
    if cases := result.get("cases"):
        lines.extend(("", " · ".join(f"{case_labels.get(case, case)} {labels.get(value['status'], value['status'])}"
                                      for case, value in cases.items())))
    if reason := result.get("error"):
        lines.extend(("", str(reason)))
    if comparison := result.get("comparison"):
        outcomes = {"tradeoffs": "各指标有改善也有退化", "observed_improvement": "观察到改善",
                    "observed_worsening": "观察到退化", "no_observed_change": "可比指标未见变化",
                    "insufficient_evidence": "可比证据不足"}
        lines.extend(("", f"改造评价：{outcomes[comparison['conclusion']]}。",
                      f"评价文件 `{comparison['evaluation_record']}`"))
    evaluation = result.get("evaluation", {})
    if evaluation.get("status") == "available":
        lines.extend(("", f"热区 `{evaluation['zone']}`，阈值 {evaluation['threshold_c']:g} °C，"
                      f"{evaluation['intervals']:,} 个匹配时步。", "",
                      "| 指标 | 基线 | 候选 | 候选 − 基线 |", "|---|---:|---:|---:|"))
        metrics = {
            "peak_air_temperature_c": "峰值气温（°C）", "mean_air_temperature_c": "平均气温（°C）",
            "hours_above_threshold": "过热小时数（h）", "degree_hours_above_threshold_c_h": "过热度时（°C·h）",
        }
        for key, name in metrics.items():
            before, after, delta = (evaluation[section][key] for section in
                                    ("baseline", "candidate", "delta_candidate_minus_baseline"))
            lines.append(f"| {name} | {before:.2f} | {after:.2f} | {delta:+.2f} |")
    elif evaluation.get("status") == "unavailable":
        lines.extend(("", f"温度指标不可用：{evaluation['reason']}"))
    if path := result.get("result"):
        lines.extend(("", f"实验结果文件 `{path}`"))
    return "\n".join(lines)


def deliver_experiment_notifications(root: Path = SESSION_ROOT) -> set[tuple[str, str]]:
    """Check durable watches and return (profile, session_id) of changed chats."""
    changed = set()
    for profile, directory in profile_directories(root):
        for path in (directory / "experiment_watches").glob("*.json"):
            try:
                session_id, refs = read_watches(path)
                if session_id is None:
                    continue
                ready = {}
                for ref in refs:
                    try:
                        result = experiment_status(*ref)
                    except (OSError, ValueError):
                        continue
                    if result["status"] in FINAL:
                        ready[ref] = format_experiment_result(ref, result)
                if not ready:
                    continue
                with session_lock(directory, session_id, blocking=False):
                    _, pending = read_watches(path)
                    observed = pending.intersection(ready)
                    if not observed:
                        continue
                    transcript = read_session(directory, session_id)
                    notices = {notification_id(ref): ready[ref] for ref in sorted(observed)}
                    if save_notifications(directory, transcript, notices):
                        changed.add((profile, session_id))
                    write_watches(path, session_id, pending - observed)
            except (OSError, ValueError, KeyError, TypeError):
                # Another wakeup or recovery pass can retry delivery.
                continue
    if changed:
        wake_experiment_listeners(root)
    return changed
