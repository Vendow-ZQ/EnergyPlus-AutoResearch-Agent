"""Local browser interface to the Agent's persisted research batches."""

import json
from functools import lru_cache
import re
from shutil import rmtree
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from typing import get_args
from urllib.parse import parse_qs, urlsplit

from ..energyplus.catalog import ModelError, get_model, read_json, read_revision, valid_id
from ..energyplus.inspection import input_path, workflow_info
from ..energyplus.run_results import read_evidence_record
from ..energyplus.scenario_runs import ACTIVE, run_scenario
from ..llm.config import list_chat_models
from ..metrics.retrofit_evaluation import annual_deltas
from ..research.activity import activity_after
from ..research.compare_fidelity import latest_confirmed
from ..research.memory import archive, memory_records, set_enabled
from ..research import matrix_job, research_job
from ..research.autoresearch import campaign, meter, workflow
from ..research.design_space import capabilities
from ..research.retrofit_options import frozen_options
from ..research.application import active_glazing_job, study_status
from ..research.outage_catalog import ANNUAL_GROUPS, METRICS, annual_inventory, inventory, selectable_zones
from ..research.outage_curve import batch_outage_curve, campaign_curve
from ..research.outage_study import (FINAL, OutageSettings, configure_planner, create_batch, drive_batch, extend_batch,
                                    remaining_strategies, replay_round, stop_batch)
from ..research.store import require_visible_study, study_path
from ..research.study_scores import annual_rows, baseline_analysis
from ..workspace import candidate_lock


STATIC = Path(__file__).with_name("web_static")
# Restrict new workbench selections without changing the inventory used for replay.
WORKBENCH_MODELS = ("taoyuan_11a_b_l0/taoyuan_20261227_r7", "liyuan_2_tower/liyuan_20261227_r4")
ROUTE = re.compile(r"/api/batches/([A-Za-z0-9][A-Za-z0-9_.-]{0,127})(?:/(stop|resume|extend|replay|prepare|planner|activity|delete|outage-curve|memory|confirmation|matrix|research|campaigns))?")
ASSETS = {"/": ("campaign.html", "text/html"),
          "/campaign.js": ("campaign.js", "text/javascript"), "/campaign.css": ("campaign.css", "text/css"),
          "/campaign_activity.js": ("campaign_activity.js", "text/javascript"),
          "/campaign_results.js": ("campaign_results.js", "text/javascript"),
          "/campaign_usage.js": ("campaign_usage.js", "text/javascript"),
          "/campaign_ui.js": ("campaign_ui.js", "text/javascript"),
          "/select.js": ("select.js", "text/javascript"),
          "/outage_chart.js": ("outage_chart.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"),
          "/markdown-it-15.0.3.mjs": ("markdown-it-15.0.3.mjs", "text/javascript")}


def driver_locked(folder: Path) -> bool:
    try:
        with candidate_lock(folder, blocking=False):
            return False
    except BlockingIOError:
        return True


def show_interruption(state, driver_active, live):
    # Do not rewrite the ledger. A detached EnergyPlus worker can outlive its driver.
    if (state["status"] in {"running", "preparing"} and not driver_active
            and (live or {}).get("status") not in ACTIVE):
        state.update(status="interrupted", error="批次驱动已中断，已保存的结果仍可用于继续实验。")


@lru_cache(maxsize=128)
def batch_summary(path, inode, size, modified, changed):
    """Cache lightweight metadata only. Recheck worker liveness on every active poll."""
    data = read_json(path)
    return {"id": data["study_id"], "title": data.get("title") or data["study_id"],
            "description": data.get("description", ""), "kind": data.get("kind", "glazing"),
            "status": data["status"], "created_at": data.get("created_at", "")}


def batches(*, include_deleted=False) -> list[dict]:
    items = []
    for path in study_path("inventory").parent.glob("*/state.json"):
        if path.parent.name.startswith(".") or path.parent.is_symlink():
            continue
        deleted = (path.parent / ".deleted").is_file()
        if deleted and not include_deleted:
            continue
        try:
            stat = path.stat()
            summary = batch_summary(path, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            if summary["kind"] == "outage" and summary["status"] in {"running", "preparing"} and not driver_locked(path.parent):
                data = read_json(path)
                show_interruption(data, False, outage_job(data))
                summary = {**summary, "status": data["status"]}
            items.append({**summary, "deleted": deleted})
        except (ValueError, KeyError, OSError):
            continue
    return sorted(items, key=lambda row: (row["created_at"], row["id"]), reverse=True)


def batch_files(folder: Path, contract: dict) -> dict:
    baseline = contract["baseline"]
    files = {"model": contract.get("model_file") or baseline.get("entry"),
             "weather": contract.get("weather", {}).get("name")}
    if contract.get("model_file") and files["weather"]:
        return files
    model_id, revision = baseline.get("model_id"), baseline.get("revision")
    if not valid_id(model_id) or not valid_id(revision):
        return files
    try:
        model = read_revision(folder / "baseline" / model_id / revision)
        if not contract.get("model_file"):
            files["model"] = input_path(model, "source")[0].relative_to(model.folder).as_posix()
        if files["weather"] is None and model.entry.suffix.lower() == ".osw":
            _, dependencies = workflow_info(model)
            files["weather"] = next((item["path"] for item in dependencies
                                     if item["kind"] == "weather" and item["status"] == "present"), None)
    except (ModelError, OSError, KeyError):
        pass
    return files


def outage_job(state: dict) -> dict | None:
    step = state["rounds"][-1] if state["rounds"] else state.get("baseline", {})
    active = state.get("active_run") or (step.get("run") if step.get("phase") != "completed" else None)
    if active:
        try:
            job = run_scenario({"action": "status", **active})
            return {key: job[key] for key in ("status", "phase", "result", "error") if key in job}
        except (ModelError, OSError):
            pass
    return None


def delete_batch(study_id: str) -> None:
    folder = study_path(study_id)
    root = folder.parent
    if not root.is_dir():
        raise FileNotFoundError("找不到该批次。")
    # Remove the batch address before deleting its files. A failed cleanup can be retried.
    pending = root / f".purging-{study_id}"
    with candidate_lock(root):
        if pending.is_symlink():
            raise ModelError("删除目录不能使用符号链接。")
        if pending.exists():
            rmtree(pending)
            return
        if not (folder / "state.json").is_file():
            raise FileNotFoundError("找不到该批次。")
        with candidate_lock(folder, blocking=False):
            state = read_json(folder / "state.json")
            rounds = state["rounds"]
            job = (outage_job(state) if state.get("kind") == "outage" else
                   active_glazing_job(rounds[-1]) if rounds else None)
            if job and job["status"] in ACTIVE:
                raise BlockingIOError("请等待实验结束或停止运行后再删除。")
            folder.rename(pending)
            rmtree(pending)


def saved_metrics(step: dict) -> dict:
    if location := step.get("metrics_record"):
        try:
            return read_evidence_record(location, "metrics")["metrics"]
        except (ModelError, OSError, ValueError, KeyError):
            pass
    return {}


def initial_report(state: dict, contract: dict) -> dict:
    case = contract["case"]
    baseline = state.get("baseline", {})
    report = {"analysis": baseline.get("analysis") or
              baseline_analysis(baseline, case.get("resilience_index"), case.get("primary_metric"))}
    if baseline and not case.get("zones"):
        report["outage_zones"] = saved_metrics(baseline).get("zones", {})
    annual = case.get("annual")
    if annual and (metrics := saved_metrics(state.get("annual_baseline", {}))):
        report["annual"] = annual_rows({"metrics": annual_deltas(metrics, metrics)}, metrics, annual["groups"],
                                       [zone.upper() for zone in annual.get("bedroom_zones", [])], baseline_only=True)
    return report


def batch_view(study_id: str) -> dict:
    folder = study_path(study_id)
    require_visible_study(folder)
    state = read_json(folder / "state.json")
    contract = read_json(folder / "contract.json")
    live = None
    driver_active = False
    if state.get("kind") != "outage":
        state = study_status(study_id)
        live = state.get("active_experiment")
    elif state["status"] in FINAL:
        driver_active = driver_locked(folder)  # independent study arms can still hold the batch lock
    else:
        driver_active = driver_locked(folder)
        live = outage_job(state)
        show_interruption(state, driver_active, live)
        if (folder / ".stop").is_file():
            state["status"] = "stopping"
    return {"state": state, "contract": contract, "live": live, "files": batch_files(folder, contract),
            "initial_report": initial_report(state, contract), "matrix": matrix_job.current_job(study_id),
            "driver_active": driver_active, "remaining_strategies": remaining_strategies(contract, state)
            if state.get("kind") == "outage" else 0}


def workbench_projection(view):
    """Drop replicated object lists and receipts only from the opt-in UI response."""
    if view["contract"].get("measure_scope") != "whole_building":
        return view
    def option(item):
        return {k:item[k] for k in ("id","type","labels","parameter") if k in item} | {
            "target": {k:v for k,v in item.get("target",{}).items()
                       if k in {"name","zone","count","represented_count","scope"}}}

    def project(row):
        result = dict(row)
        if row.get("candidate"):
            result["candidate"] = option(row["candidate"])
        if row.get("build") and row.get("candidate",{}).get("labels"):
            result["build"] = {"candidate_record": row["build"].get("candidate_record")}
        if row.get("submitted_input"):
            result["submitted_input"] = {"actual_idf": {k:v for k,v in row["submitted_input"].get("actual_idf",{}).items()
                                                        if k in {"value","target_count","construction"}}}
        if row.get("annual"):
            result["annual"] = {k:v for k,v in row["annual"].items() if k not in {"build","submitted_input"}}
        return result

    state, contract = dict(view["state"]), dict(view["contract"])
    contract["candidates"] = [option(o) for o in contract.get("candidates",[])]
    state["rounds"] = [project(r) for r in state["rounds"]]
    for k in ("pending_hypothesis", "next_hypothesis"):
        if state.get(k):
            state[k] = project(state[k])
    return dict(view, state=state, contract=contract)


def start_driver(study_id: str, *, prepare_only=False) -> None:
    Thread(target=drive_batch, args=(study_id,), kwargs={"prepare_only": prepare_only},
           name=f"research-{study_id}", daemon=True).start()


class WorkbenchHandler(BaseHTTPRequestHandler):
    def respond(self, status: int, body: bytes, mime: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def reply(self, status: int, payload) -> None:
        self.respond(status, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(), "application/json")

    def allowed_host(self) -> bool:
        port = self.server.server_port
        return self.headers.get("Host") in {f"localhost:{port}", f"127.0.0.1:{port}"}

    def stream_activity(self, folder: Path, *, source=None) -> None:
        require_visible_study(folder)
        cursor = self.headers.get("Last-Event-ID", "")
        offset = int(cursor) if re.fullmatch(r"[0-9]{1,18}", cursor) else 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.connection.settimeout(10)
        try:
            self.wfile.write(b"retry: 1500\n\n")
            keepalive = monotonic() + 8
            while (folder / "state.json").is_file() and not (folder / ".deleted").is_file():
                initial = offset
                for offset, record in activity_after(source or folder, offset):
                    self.wfile.write(f"id: {offset}\nevent: activity\ndata: ".encode() + record + b"\n\n")
                if offset != initial:
                    keepalive = monotonic() + 8
                    continue
                if monotonic() >= keepalive:
                    self.wfile.write(b": keepalive\n\n")
                    keepalive = monotonic() + 8
                sleep(0.15)
        except OSError:
            return

    def do_GET(self) -> None:
        if not self.allowed_host():
            return self.reply(403, {"error": "请通过本机地址访问。"})
        url = urlsplit(self.path)
        try:
            if url.path in ASSETS:
                name, mime = ASSETS[url.path]
                return self.respond(200, (STATIC / name).read_bytes(), mime)
            if url.path in ("/classic", "/usage"):
                self.send_response(302)
                self.send_header("Location", "/#usage" if url.path == "/usage" else "/#planner")
                self.end_headers()
                return
            if url.path == "/api/usage":
                from ..research.usage import batch_snapshot
                data = batch_snapshot()
                for item in data["studies"]:
                    if item["status"] in {"running", "preparing"} and not driver_locked(study_path(item["study"])):
                        item["status"] = "interrupted"
                return self.reply(200, data)
            if url.path == "/api/replications":
                from ..research.replication import replications
                return self.reply(200, replications())
            if url.path == "/api/memories":
                from ..research.notebook import notebook
                return self.reply(200, notebook())
            if url.path == "/api/context":
                from ..research.evidence import ledger
                return self.reply(200, ledger())
            if url.path == "/api/options":
                models, weather = inventory()
                by_id = {model["id"]: model for model in models}
                models = [by_id[key] for key in WORKBENCH_MODELS if key in by_id]
                return self.reply(200, {"models": models, "weather": [weather[m["weather_id"]][1] for m in models],
                                        "annual_weather": [data for _, data in annual_inventory(weather).values()],
                                        "annual_groups": ANNUAL_GROUPS,
                                        "search_goals": get_args(OutageSettings.model_fields["search_goal"].annotation),
                                        "metrics": [row for key, row in METRICS.items() if key.startswith("SET.")],
                                        "planners": [vars(choice) for choice in list_chat_models()]})
            if url.path == "/api/targets":
                values = parse_qs(url.query)
                model = get_model(values.get("model_id", [None])[0], values.get("revision", [None])[0])
                all_options = frozen_options(model)
                options = [{**{k:o[k] for k in ("id", "parameter", "labels", "type")},
                            "scope":o["target"].get("scope"), "required":o["target"].get("required_scenario")} for o in all_options]
                return self.reply(200, {"zones": selectable_zones(model), "options": options,
                                        "capabilities": capabilities(all_options, all_options)})
            if url.path == "/api/batches":
                include_deleted = parse_qs(url.query).get("include_deleted") == ["1"]
                return self.reply(200, {"batches": batches(include_deleted=include_deleted)})
            if url.path in ("/api/research", "/api/research-usage", "/api/research-tree"):
                records = []
                standalone = []
                for row in batches():
                    if row["kind"] != "outage":
                        continue
                    study = row["id"]
                    records.extend(campaign.listing(study))
                    root = research_job.root(study)
                    if url.path == "/api/research" and root.is_dir():
                        for session in research_job.sessions(study)["sessions"]:
                            if not research_job.optional(root/session["id"]/"ledger"/"research.json").get("campaign"):
                                standalone.append(dict(session, study=study))
                records.sort(key=lambda r: r["created"], reverse=True)
                if url.path in ("/api/research-usage", "/api/research-tree"):
                    from ..research.usage import batch_snapshot
                    data = batch_snapshot()
                    baseline = {r["study"]: row for r in data["studies"] for row in r["rounds"] if row["round"] == 0}
                    for row in records:
                        path = campaign.folder(row["study"], row["id"])
                        row.update(meter.usage(path, row["status"], baseline.get(row["study"])))
                    if url.path == "/api/research-tree":
                        from ..research.autoresearch.hierarchy import project
                        family = parse_qs(url.query).get("family", [None])[0]
                        roots = project(records, family)
                        return self.reply(200, dict(data, roots=roots))
                    return self.reply(200, dict(data, campaigns=records))
                return self.reply(200, dict(campaigns=records, sessions=standalone))
            if url.path == "/api/environments":
                items = []
                for row in batches():
                    if row["kind"] != "outage":
                        continue
                    try:
                        env = campaign.baseline(row["id"])
                        items.append({k: env[k] for k in ("study", "title", "date", "duration", "model", "weather", "hour")} |
                                     {"zones": len(env["zones"]), "zone_ids": list(env["zones"])})
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                return self.reply(200, {"items": items})
            if match := ROUTE.fullmatch(url.path):
                if match[2] is None:
                    view = batch_view(match[1])
                    if parse_qs(url.query).get("view") == ["workbench"]:
                        view = workbench_projection(view)
                    return self.reply(200, view)
                if match[2] == "research":
                    return self.reply(200, research_job.sessions(match[1], parse_qs(url.query).get("session", [None])[0]))
                if match[2] == "campaigns":
                    query = parse_qs(url.query)
                    data = campaign.dashboard(match[1], query.get("id", [None])[0])
                    if "initial" in query:
                        root = research_job.root(match[1])
                        sessions = research_job.sessions(match[1])["sessions"]
                        data.update(environment=campaign.baseline(match[1]), sessions=[
                            s for s in sessions if not research_job.optional(
                                root/s["id"]/"ledger"/"research.json").get("campaign")])
                    return self.reply(200, data)
                if match[2] == "confirmation":
                    require_visible_study(study_path(match[1]))
                    return self.reply(200, latest_confirmed(match[1]))
                if match[2] == "activity":
                    identity = parse_qs(url.query).get("campaign", [None])[0]
                    source = campaign.folder(match[1], identity) if identity else None
                    return self.stream_activity(study_path(match[1]), source=source)
                if match[2] == "outage-curve":
                    query = parse_qs(url.query)
                    if "campaign" in query:
                        return self.reply(200, campaign_curve(match[1], query["campaign"][0],
                            query["batch"][0], query["run"][0], query.get("zone", [""])[0],
                            query.get("index", ["SET"])[0]))
                    return self.reply(200, batch_outage_curve(match[1], int(query.get("round", ["0"])[0]),
                                                             query.get("zone", [""])[0], query.get("index", ["SET"])[0]))
            self.reply(404, {"error": "找不到该页面。"})
        except FileNotFoundError as error:
            self.reply(404, {"error": str(error)})
        except (OSError, ValueError, KeyError) as error:
            self.reply(400, {"error": str(error)})

    def do_POST(self) -> None:
        origin = self.headers.get("Origin")
        if not self.allowed_host() or (origin and origin != f"http://{self.headers.get('Host')}"):
            return self.reply(403, {"error": "请通过本机工作台操作。"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "请求需要 JSON 格式。"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32768:
                return self.reply(413, {"error": "请求长度不符合要求。"})
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ModelError("请求需要 JSON 对象。")
            if self.path == "/api/memories/reflect":
                from ..research.reflection import destination, refresh
                batch = payload.get("batch")
                if (not any(r["batch"] == batch and r["enabled"] for r in memory_records())
                        or payload.get("destination") != destination(batch)):
                    raise ModelError("Memory source or model changed.")
                report = refresh(batch, retry=True)
                return self.reply(200, {"status": report["status"] if report else "failed"})
            if self.path == "/api/memories":
                if (set(payload) != {"batch", "enabled"}
                        or not any(item["batch"] == payload["batch"] for item in memory_records())):
                    raise ModelError("找不到可管理的实验记忆。")
                set_enabled(payload["batch"], payload["enabled"])
                return self.reply(200, {"batch": payload["batch"], "enabled": payload["enabled"]})
            if self.path == "/api/research":
                request = campaign.PlanRequest.model_validate(payload.get("request"))
                workflow.title(payload.get("name"), "2000-01-01", request.language)
                settings = payload.get("conditions")
                if not isinstance(settings, dict) or set(settings) != {
                    "model_id", "revision", "zones", "weather_id", "outage_date", "start_hour", "outage_hours"
                } or not settings["zones"]:
                    raise ModelError("请选择完整的研究条件。")
                identity = create_batch(dict(settings, resilience_index="SET", max_rounds=1, policy="reference",
                                             report_metrics=request.report_metrics))
                selected = workflow.start(identity, dict(action="start_plan", name=payload.get("name"),
                                                         request=request.model_dump()), prepare=True)
                return self.reply(202, campaign.dashboard(identity, selected))
            if self.path == "/api/batches":
                identity = create_batch(payload)
                start_driver(identity, prepare_only=True)
                return self.reply(201, {"id": identity})
            if (match := ROUTE.fullmatch(self.path)) and match[2] not in {None, "activity", "outage-curve", "confirmation"}:
                identity, action = match.groups()
                if action == "campaigns":
                    try:
                        return self.reply(200, campaign.action(identity, payload))
                    except BlockingIOError:
                        return self.reply(409, {"error": "该基准已有任务运行，请等待当前操作结束。"})
                    except RuntimeError as error:
                        return self.reply(400, {"error": str(error)})
                if action == "research":
                    if set(payload) == {"stop"}:
                        research_job.stop(identity, payload["stop"])
                        return self.reply(202, {"id": identity})
                    try:
                        return self.reply(202, {"session": research_job.submit(identity, payload)})
                    except BlockingIOError:
                        return self.reply(409, {"error": "批次已有任务运行中。"})
                if action == "matrix":
                    require_visible_study(study_path(identity))
                    if set(payload) == {"stop"}:
                        matrix_job.stop(identity, payload["stop"])
                        return self.reply(202, {"id": identity})
                    try:
                        return self.reply(202, {"job_id": matrix_job.submit(identity, payload)})
                    except BlockingIOError:
                        return self.reply(409, {"error": "批次已有任务运行中。"})
                if action == "memory":
                    if payload != {"confirm": identity}:
                        raise ModelError("请明确指定要归档的批次。")
                    return self.reply(200, {"key": archive(identity)})
                if action == "delete":
                    if payload != {"confirm": identity}:
                        raise ModelError("请确认要永久删除的批次。")
                    try:
                        delete_batch(identity)
                    except BlockingIOError:
                        return self.reply(409, {"error": "请等待实验结束或停止运行后再删除。"})
                    return self.reply(200, {"id": identity})
                if action == "planner":
                    try:
                        configure_planner(identity, payload)
                    except BlockingIOError:
                        return self.reply(409, {"error": "请在开始前或批次暂停时更换模型。"})
                    return self.reply(200, {"id": identity})
                if action == "replay":
                    if set(payload) != {"round"}:
                        raise ModelError("请选择要复跑的轮次。")
                    try:
                        replay_round(identity, payload["round"])
                    except BlockingIOError:
                        return self.reply(409, {"error": "请在批次结束或停止后复跑。"})
                    start_driver(identity)
                    return self.reply(202, {"id": identity})
                if action == "extend":
                    if set(payload) != {"rounds"}:
                        raise ModelError("请选择要追加的轮数。")
                    try:
                        extend_batch(identity, payload["rounds"])
                    except BlockingIOError:
                        return self.reply(409, {"error": "当前批次结束或停止后才能追加轮次。"})
                    start_driver(identity)
                    return self.reply(202, {"id": identity})
                view = batch_view(identity)
                state = view["state"]
                if view["driver_active"] and state["status"] not in {"running", "preparing", "stopping"}:
                    return self.reply(409, {"error": "批次已有任务运行中。"})
                baseline_status = state.get("baseline_status")
                if action == "prepare":
                    if not baseline_status or baseline_status == "ready" or view["driver_active"]:
                        return self.reply(409, {"error": "该批次在当前状态下无法准备基准。"})
                    start_driver(identity, prepare_only=True)
                    return self.reply(202, {"id": identity})
                if state.get("kind") != "outage" or state["status"] in FINAL:
                    return self.reply(409, {"error": "该批次在当前状态下无法执行此操作。"})
                if action == "resume" and baseline_status not in {None, "ready"}:
                    return self.reply(409, {"error": "基准准备完成后才能开始实验。"})
                if action == "stop" and not stop_batch(identity):
                    return self.reply(409, {"error": "批次已经结束。"})
                start_driver(identity, prepare_only=action == "stop" and baseline_status in {"needed", "preparing", "failed"})
                return self.reply(202, {"id": identity})
            self.reply(404, {"error": "找不到该操作。"})
        except FileNotFoundError as error:
            self.reply(404, {"error": str(error)})
        except (OSError, ValueError, KeyError) as error:
            self.reply(400, {"error": str(error)})

    def log_message(self, message: str, *args) -> None:
        if not (self.command == "GET" and self.path.startswith("/api/")):
            super().log_message(message, *args)


def serve(port: int) -> int:
    if not 1 <= port <= 65535:
        raise OSError("端口须在 1 至 65535 之间。")
    with ThreadingHTTPServer(("127.0.0.1", port), WorkbenchHandler) as server:
        print(f"AutoResearch 工作台  http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0
