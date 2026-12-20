"""Run a candidate OpenStudio workflow with its own inputs and results."""

import fcntl
import json
import os
import signal
import subprocess
from time import monotonic
from collections.abc import Callable
from pathlib import Path
from sys import executable as python_executable, float_info
from threading import Thread

from .. import workspace
from .openstudio import resolve_openstudio
from ..workspace import atomic_text, candidate_lock, candidate_path, command_environment, display_path, fingerprint
from .candidates import copy_model_tree
from .catalog import ModelError, ModelRevision, local_path, read_json
from .inspection import external_dependencies, read_input, workflow_info
from .run_state import openstudio_run_folder, read_run_status


CAPACITY_MEASURES = {"set_zone_sensible_capacity", "set_zone_humidity_capacity"}
EDITABLE_WORKFLOW_KEYS = {"seed_file", "weather_file", "run_directory", "steps"}


def validate_steps(steps: list[dict], original: list[dict]) -> None:
    if steps == original:
        return
    if len(steps) != len(original):
        raise ModelError("Preserve the registered workflow's measure sequence.")
    for step, previous in zip(steps, original, strict=True):
        if step == previous:
            continue
        measure = previous.get("measure_dir_name")
        arguments = step.get("arguments")
        expected = {**previous, "arguments": arguments}
        if measure not in CAPACITY_MEASURES or step != expected or not isinstance(arguments, dict):
            raise ModelError("Only the registered capacity measure arguments may be changed.")
        if arguments.keys() != {"zone_multipliers_json"}:
            raise ModelError("Provide only zone_multipliers_json for the capacity measure.")
        try:
            multipliers = json.loads(arguments["zone_multipliers_json"])
        except (TypeError, ValueError) as error:
            raise ModelError("zone_multipliers_json must be a JSON object of zone names and positive multipliers.") from error
        if not isinstance(multipliers, dict) or not multipliers or any(
            not zone.strip() or type(value) not in (float, int) or not 0 < value <= float_info.max
            for zone, value in multipliers.items()
        ):
            raise ModelError("Use named zones with positive, finite capacity multipliers.")


def resolve_workflow_inputs(model_root: Path, record: dict) -> tuple[Path, dict, Path, Path, list[dict]]:
    entry = local_path(model_root, record["entry"])
    if entry.suffix.lower() != ".osw":
        raise ModelError("OpenStudio execution requires a registered OSW workflow.")
    workflow = read_json(entry)
    original = record["original_workflow"]
    if {k: v for k, v in workflow.items() if k not in EDITABLE_WORKFLOW_KEYS} != {
        k: v for k, v in original.items() if k not in EDITABLE_WORKFLOW_KEYS
    }:
        raise ModelError("Preserve the registered settings and search paths in the workflow.")
    model = ModelRevision(model_root, entry, {})
    info, dependencies = workflow_info(model)
    validate_steps(info["steps"], original.get("steps", []))
    refs = {item["kind"]: item for item in dependencies if item["kind"] in {"seed", "weather"}}
    if refs.keys() != {"seed", "weather"} or any(item["status"] != "present" for item in dependencies):
        raise ModelError("The candidate OSW needs a local OSM seed, EPW weather file, and all registered measures.")
    seed = local_path(model_root, refs["seed"]["path"])
    weather = local_path(model_root, refs["weather"]["path"])
    if seed.suffix.lower() != ".osm" or weather.suffix.lower() != ".epw":
        raise ModelError("Use an OSM seed and an EPW weather file.")
    return entry, workflow, seed, weather, dependencies


def prepare_workflow(model_root: Path, record: dict, simulation: Path) -> Path:
    entry, workflow, seed, weather, _ = resolve_workflow_inputs(model_root, record)
    external = external_dependencies(ModelRevision(model_root, entry, {}), seed, read_input(seed)["objects"])
    if any(item["status"] != "present" for item in external):
        raise ModelError("Resolve external OSM files inside the candidate before running the workflow.")
    # Keep the OSW in its copied location so relative measure and resource paths retain their meaning.
    workflow.update(seed_file=str(seed), weather_file=str(weather), run_directory=str(simulation))
    atomic_text(entry, json.dumps(workflow, ensure_ascii=False, indent=2))
    return entry


class RunCancelled(Exception):
    """The owner requested that this simulation stop."""


def launch_solver(argv: list[str], workflow: Path, log: Path, timeout: int, cancel_file: Path | None = None) -> int:
    if cancel_file is not None and cancel_file.is_file():
        raise RunCancelled
    with log.open("wb") as stream, subprocess.Popen(
        argv, cwd=workflow.parent, env=command_environment(), stdin=subprocess.DEVNULL,
        stdout=stream, stderr=subprocess.STDOUT, start_new_session=True,
    ) as process:
        deadline = monotonic() + timeout
        try:
            while True:
                if cancel_file is not None and cancel_file.is_file():
                    raise RunCancelled
                try:
                    remaining = max(0, deadline - monotonic())
                    return process.wait(timeout=min(remaining, 0.5) if cancel_file else remaining)
                except subprocess.TimeoutExpired:
                    if monotonic() >= deadline:
                        raise
        except (RunCancelled, subprocess.TimeoutExpired):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise


# Existing OpenStudio callers and native EnergyPlus share process cancellation.
launch_openstudio = launch_solver


def finish_run(
    run_dir: Path, record: dict, result: dict, timeout: int, executable: Path | None = None, *,
    configure: Callable[[Path], None] | None = None,
    audit: Callable[[Path], dict] | None = None,
    cancel_file: Path | None = None,
) -> dict:
    state = run_dir / "result.json"
    action = result["action"]
    simulation = run_dir / "simulation"
    log = run_dir / "launcher.log"
    artifacts = [log, *(simulation / name for name in ("in.idf", "run.log", "eplusout.end", "eplusout.err", "eplusout.sql"))]
    try:
        if cancel_file is not None and cancel_file.is_file():
            raise RunCancelled
        result.update(status="running", phase="checking_inputs")
        atomic_text(state, json.dumps(result))
        workflow = prepare_workflow(run_dir / "inputs", record, simulation)
        if configure is not None:
            configure(workflow)
        result["workflow"] = display_path(workflow)
        artifacts.append(workflow.with_name("out.osw"))
        command = [str(executable or resolve_openstudio()), "run", "--no-lifecyclecosts", "-w", str(workflow)]
        if action == "translate":
            command.append("--measures_only")
        log.touch()
        result.setdefault("files", {})["launcher.log"] = display_path(log)
        result["phase"] = "simulating" if action == "run" else "translating"
        atomic_text(state, json.dumps(result))
        exit_code = (launch_openstudio(command, workflow, log, timeout, cancel_file)
                     if cancel_file is not None else launch_openstudio(command, workflow, log, timeout))
        result["exit_code"] = exit_code
        end = simulation / "eplusout.end"
        if exit_code or not (simulation / "in.idf").is_file() or (
            action == "run" and (not end.is_file() or "Completed Successfully" not in end.read_text())
        ):
            raise ModelError("OpenStudio did not produce the expected completed output. Check the run logs.")
        if audit is not None:
            result["phase"] = "auditing"
            atomic_text(state, json.dumps(result))
            result["audit"] = audit(simulation)
        if action == "run":
            result["artifact_sha256"] = {name: fingerprint(simulation / name) for name in ("in.idf", "eplusout.sql")
                                         if (simulation / name).is_file()}
        result["status"] = "translated" if action == "translate" else "completed"
        result["phase"] = "finished"
    except RunCancelled:
        result.update(status="cancelled", error="Simulation stopped by the study owner.")
    except subprocess.TimeoutExpired:
        result.update(status="timed_out", error="OpenStudio reached its process time limit.")
    except (OSError, ModelError) as error:
        result.update(status="failed", error=str(error))

    for path in artifacts:
        if path.is_file():
            result.setdefault("files", {})[path.name] = display_path(path)
    atomic_text(state, json.dumps(result))
    return result


def launch_worker(run_dir: Path, result: dict, module: str, args: list[str], executable: Path, *,
                  extra_fds: tuple[int, ...] = ()) -> subprocess.Popen:
    log = run_dir / "worker.log"
    with (run_dir / ".worker.lock").open("wb") as lock, log.open("wb") as stream:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result.update(status="queued", background=True, files={"worker.log": display_path(log)})
        atomic_text(run_dir / "result.json", json.dumps(result))
        env = {**command_environment(), "OPENSTUDIO_CLI": str(executable)}
        if energyplus := os.environ.get("ENERGYPLUS_EXE"):
            env["ENERGYPLUS_EXE"] = energyplus
        # The worker inherits the locked descriptor. Closing it here leaves the lock with the worker.
        return subprocess.Popen(
            [python_executable, "-m", module, str(workspace.AGENT_ROOT), *args],
            cwd=Path(__file__).resolve().parents[2],
            env=env, stdin=subprocess.DEVNULL,
            stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, pass_fds=(lock.fileno(), *extra_fds),
        )


def wait_for_worker(worker: subprocess.Popen, seconds: int, run_dir: Path) -> dict:
    try:
        worker.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        Thread(target=worker.wait, daemon=True).start()
    return read_run_status(run_dir)


def start_worker(run_dir: Path, result: dict, timeout: int) -> subprocess.Popen:
    executable = resolve_openstudio()
    args = [result["candidate_id"], result["run_id"], str(executable), str(timeout)]
    return launch_worker(run_dir, result, "agent.energyplus.simulation_worker", args, executable)


def run_openstudio(values: dict) -> dict:
    action = values["action"]
    if action == "version":
        executable = resolve_openstudio()
        process = subprocess.run([str(executable), "--version"], capture_output=True, text=True,
                                 env=command_environment(), timeout=15, check=False)
        if process.returncode:
            raise ModelError(f"OpenStudio --version exited with code {process.returncode}.")
        return {"status": "available", "version": process.stdout.strip()}

    candidate_id = values.get("candidate_id", "")
    candidate = candidate_path(candidate_id)
    run_id = values.get("run_id", "")
    run_dir = openstudio_run_folder(candidate_id, run_id)
    state = run_dir / "result.json"
    if action == "status":
        return read_run_status(run_dir)

    record = read_json(candidate / "candidate.json")
    timeout = values.get("timeout_seconds", 600)
    wait = values.get("wait_seconds")
    worker = None
    result = {"status": "preparing", "action": action, "candidate_id": candidate_id, "run_id": run_id,
              "result": display_path(state)}
    with candidate_lock(candidate):
        if state.is_file():
            previous = read_run_status(run_dir)
            if previous["action"] != action:
                raise ModelError("This run_id already belongs to a different action. Use a new run_id.")
            return previous
        run_dir.mkdir(parents=True, exist_ok=False)
        atomic_text(state, json.dumps(result))
        try:
            copy_model_tree(local_path(candidate, "model"), run_dir / "inputs")
            if wait is not None:
                worker = start_worker(run_dir, result, timeout)
        except (OSError, ModelError) as error:
            result.update(status="failed", error=str(error))
            atomic_text(state, json.dumps(result))
            return result

    if worker is None:
        return finish_run(run_dir, record, result, timeout)
    return wait_for_worker(worker, wait, run_dir)
