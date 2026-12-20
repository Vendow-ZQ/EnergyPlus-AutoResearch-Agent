"""Inspect model inputs and answer bounded object queries without running simulations."""

from collections import Counter
from functools import lru_cache
from dataclasses import dataclass, field as data_field
from pathlib import Path
from typing import Any

from ..workspace import display_path, fingerprint, workspace_path
from .candidates import open_candidate
from .catalog import NATIVE_SUFFIXES, ModelError, ModelRevision, get_model, local_path, read_json, valid_id
from .native import read_native
from .openstudio import read_osm


OVERVIEW_SETTINGS = {
    "runperiod": (3, {
        "beginmonth", "begindayofmonth", "beginyear", "endmonth", "enddayofmonth", "endyear",
    }),
    "timestep": (1, {"numberoftimestepsperhour"}),
    "simulationcontrol": (1, {
        "dozonesizingcalculation", "dosystemsizingcalculation", "doplantsizingcalculation",
        "runsimulationforsizingperiods", "runsimulationforweatherfilerunperiods",
    }),
    "weatherfile": (1, {"city", "path", "startdate", "enddate"}),
    "site:location": (1, {"latitude", "longitude", "timezone", "elevation"}),
    "output:meter": (6, {"keyname", "reportingfrequency", "meterfileonly"}),
}


def field_key(name: str) -> str:
    return "".join(character for character in name.casefold() if character.isalnum())


def overview_settings(objects: list[dict]) -> dict:
    sections: dict[str, dict] = {}
    for obj in objects:
        kind = obj["type"].casefold().removeprefix("os:")
        if kind not in OVERVIEW_SETTINGS:
            continue
        limit, field_names = OVERVIEW_SETTINGS[kind]
        section = sections.setdefault(obj["type"], {"count": 0, "objects": []})
        section["count"] += 1
        if len(section["objects"]) < limit:
            section["objects"].append({
                **{key: obj[key] for key in ("id", "type", "name")},
                "fields": [field for field in obj["fields"] if field_key(field["field"]) in field_names],
            })
    return sections


def dependency(model: ModelRevision, kind: str, value: Any, bases: list[Path]) -> dict:
    valid = []
    for base in bases:
        try:
            path = local_path(model.folder, value, base=base)
        except ModelError:
            continue
        valid.append(path)
        files = [path / "measure.rb", path / "measure.py"] if kind == "measure" else [path]
        if any(file.is_file() and file.resolve().is_relative_to(model.folder) for file in files):
            return {"kind": kind, "path": path.relative_to(model.folder).as_posix(), "status": "present"}
    label = valid[0].relative_to(model.folder).as_posix() if valid else value
    return {"kind": kind, "path": label, "status": "missing" if valid else "outside_revision"}


def workflow_info(model: ModelRevision) -> tuple[dict, list[dict]]:
    workflow = read_json(model.entry)
    root = local_path(model.folder, workflow.get("root", "."), base=model.entry.parent)

    def search_paths(key: str, default: tuple[str, ...]) -> list[Path]:
        entries = workflow.get(key, list(default))
        if not isinstance(entries, list):
            raise ModelError(f"OSW {key} must be an array of paths.")
        paths = []
        for entry in entries:
            try:
                paths.append(local_path(model.folder, entry, base=root))
            except ModelError:
                if key in workflow:
                    raise
        return paths

    paths = search_paths("file_paths", ("files", "weather", "../../files", "../../weather", "."))
    measures = search_paths("measure_paths", ("measures", "../../measures", "."))
    seed = dependency(model, "seed", workflow.get("seed_file"), paths)
    deps = [seed]
    if weather := workflow.get("weather_file"):
        deps.append(dependency(model, "weather", weather, paths))
    steps = workflow.get("steps", [])
    if not isinstance(steps, list) or any(not isinstance(step, dict) for step in steps):
        raise ModelError("OSW steps must be an array of objects.")
    for step in steps:
        if measure := step.get("measure_dir_name"):
            deps.append(dependency(model, "measure", measure, measures))
    return {"seed": seed, "steps": steps}, deps


def input_path(model: ModelRevision, view: Any, workflow: dict | None = None) -> tuple[Path, str]:
    if view not in ("source", "solver"):
        raise ModelError("view must be source or solver.")
    if model.entry.suffix.lower() in NATIVE_SUFFIXES and (view == "source" or "solver_input" not in model.manifest):
        return model.entry, "native_input"
    if view == "solver":
        if "solver_input" not in model.manifest:
            raise ModelError("No archived solver input is registered for this revision (manifest.json: solver_input).")
        path = local_path(model.folder, model.manifest["solver_input"])
        if path.suffix.lower() not in NATIVE_SUFFIXES or not path.is_file():
            raise ModelError("solver_input must point to an existing IDF or epJSON file.")
        return path, "archived_solver_input"
    if model.entry.suffix.lower() == ".osm":
        return model.entry, "openstudio_seed"
    workflow = workflow if workflow is not None else workflow_info(model)[0]
    seed = workflow["seed"]
    if seed["status"] != "present" or Path(seed["path"]).suffix.lower() != ".osm":
        raise ModelError("The OSW does not resolve to a readable OSM seed in this revision.")
    return local_path(model.folder, seed["path"]), "openstudio_seed"


@dataclass(frozen=True)
class SeedKey:
    sha256: str
    path: Path = data_field(compare=False)


@lru_cache(maxsize=2)
def parsed_seed(key: SeedKey):
    data = read_osm(key.path)
    if fingerprint(key.path) != key.sha256:
        raise ModelError("Seed changed while reading it.")
    data["objects"].sort(key=lambda obj: (obj["type"].casefold(), obj["name"].casefold(), obj["id"]))
    return data


@lru_cache(maxsize=4)
def cached_input(path: Path, signature: tuple[int, ...]) -> dict:
    if path.suffix.lower() == ".osm":
        return parsed_seed(SeedKey(fingerprint(path), path))
    data = read_native(path)
    data["objects"].sort(key=lambda obj: (obj["type"].casefold(), obj["name"].casefold(), obj["id"]))
    return data


def read_input(path: Path) -> dict:
    stat = path.stat()
    return cached_input(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


def provenance(model: ModelRevision, path: Path, stage: str, data: dict) -> dict:
    info = {"stage": stage, "file": path.relative_to(model.folder).as_posix(), "version": data["version"]}
    if "schema_version" in data:
        info["schema_version"] = data["schema_version"]
    return info


def external_dependencies(model: ModelRevision, path: Path, objects: list[dict]) -> list[dict]:
    related_fields = {
        "Schedule:File": {"file_name"},
        "Schedule:File:Shading": {"file_name"},
        "OS:External:File": {"file name", "file path"},
    }
    return [
        {**dependency(model, "external_file", field["value"], [path.parent, model.folder]), "object": obj["name"]}
        for obj in objects if obj["type"] in related_fields
        for field in obj["fields"]
        if field["field"].casefold() in related_fields[obj["type"]] and field["source"] == "explicit"
    ]


def inspect_model(values: dict[str, Any]) -> dict:
    model = get_model(values.get("model_id"), values.get("revision"))
    view = values.get("view", "source")
    workflow, deps = workflow_info(model) if model.entry.suffix.lower() == ".osw" else (None, [])
    dependencies = model.manifest.get("dependencies", [])
    if not isinstance(dependencies, list):
        raise ModelError("manifest.json dependencies must be an array of relative file paths.")
    deps.extend(dependency(model, "declared_file", value, [model.folder]) for value in dependencies)
    if weather := model.manifest.get("weather"):
        deps.append(dependency(model, "weather", weather, [model.folder]))
    if "solver_input" in model.manifest:
        deps.append(dependency(model, "archived_solver_input", model.manifest["solver_input"], [model.folder]))
    report = {"model": model.describe(), "workflow": workflow}
    if view == "both":
        source = inspect_view(model, "source", workflow, deps)
        if model.entry.suffix.lower() in NATIVE_SUFFIXES and "solver_input" not in model.manifest:
            solver = {"same_as": "source"}
        else:
            solver = inspect_view(model, "solver", workflow, deps)
        return {**report, "views": {"source": source, "solver": solver}}
    return {**report, **inspect_view(model, view, workflow, deps)}


def inspect_view(model: ModelRevision, view: str, workflow: dict | None, deps: list[dict]) -> dict:
    try:
        path, stage = input_path(model, view, workflow)
        data = read_input(path)
    except ModelError as exc:
        return {"dependencies": deps, "error": str(exc)}
    objects = data["objects"]
    dependencies = [*deps, *external_dependencies(model, path, objects)]
    types = Counter(obj["type"] for obj in objects)
    return {
        "dependencies": dependencies,
        "source": provenance(model, path, stage, data),
        "missing_dependencies": sum(item["status"] != "present" for item in dependencies),
        "summary": {
            "objects": len(objects),
            "spaces": types["OS:Space" if stage == "openstudio_seed" else "Space"],
            "thermal_zones": types["OS:ThermalZone" if stage == "openstudio_seed" else "Zone"],
            "object_types": dict(types),
        },
        "settings": overview_settings(objects),
    }


def query_model_objects(values: dict[str, Any]) -> dict:
    view = values.get("view", "source")
    candidate_id = values.get("candidate_id")
    run_id = values.get("run_id")
    if candidate_id is None:
        if run_id is not None:
            raise ModelError("Use run_id with candidate_id and view=solver.")
        model = get_model(values.get("model_id"), values.get("revision"))
        path, stage = input_path(model, view)
        identity = {"model": model.describe()}
    else:
        if "model_id" in values or "revision" in values:
            raise ModelError("Provide candidate_id or a registered model_id and revision.")
        model, record = open_candidate(candidate_id)
        identity = {"candidate_id": candidate_id, "baseline": record["baseline"]}
        if view == "solver":
            if not valid_id(run_id):
                raise ModelError("Provide the run_id of a translated or completed candidate run.")
            run_dir = workspace_path(f"workbench/{candidate_id}/runs/{run_id}")
            run = read_json(workspace_path(display_path(run_dir / "result.json")))
            if run.get("status") not in {"translated", "completed"} or "in.idf" not in run.get("files", {}):
                raise ModelError("This run has no verified solver input. Translate or run the candidate first.")
            path = workspace_path(run["files"]["in.idf"])
            if not path.is_relative_to(run_dir):
                raise ModelError("The solver input must belong to the selected run.")
            model = ModelRevision(run_dir, path, {})
            stage = "candidate_solver_input"
            identity["run_id"] = run_id
        else:
            if run_id is not None:
                raise ModelError("Use run_id with view=solver. The source view reads the current candidate.")
            path, stage = input_path(model, view)
    data = read_input(path)
    by_field = {"object_type": "type", "name": "name", "object_id": "id"}
    filters = {field: values[key].casefold() for key, field in by_field.items() if key in values}
    needle = values.get("name_contains", "").casefold()
    matches = [
        obj for obj in data["objects"]
        if needle in obj["name"].casefold() and all(obj[field].casefold() == term for field, term in filters.items())
    ]
    offset, limit = values.get("offset", 0), values.get("limit", 10)
    field_offset, field_limit = values.get("field_offset", 0), values.get("field_limit", 30)
    field_names = {field_key(name) for name in values.get("field_names", ())}
    include_fields = values.get("include_fields", bool(field_names) or "name" in values or "object_id" in values)
    page = []
    for obj in matches[offset:offset + limit]:
        item = {key: obj[key] for key in ("id", "type", "name")}
        if include_fields:
            fields = obj["fields"]
            if field_names:
                fields = [field for field in fields if field_key(field["field"]) in field_names]
            end = field_offset + field_limit
            item.update(fields=fields[field_offset:end], total_fields=len(fields),
                        next_field_offset=end if end < len(fields) else None)
        page.append(item)
    source = provenance(model, path, stage, data)
    if candidate_id is not None:
        source["workspace_path"] = display_path(path)
    return {
        **identity, "source": source,
        "total_matches": len(matches), "objects": page,
        "next_offset": offset + limit if offset + limit < len(matches) else None,
    }
