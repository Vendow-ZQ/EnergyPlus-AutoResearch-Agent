"""Read native EnergyPlus inputs as epJSON and resolve schema references."""

import os
import re
import shutil
import subprocess
from collections import defaultdict
from functools import lru_cache
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .catalog import ModelError, read_json


def energyplus_executable() -> Path | None:
    configured = os.environ.get("ENERGYPLUS_EXE")
    executable = shutil.which(configured or "energyplus")
    if executable:
        return Path(executable).resolve()
    if not configured:
        for candidate in (os.environ.get("OPENSTUDIO_CLI"), "openstudio"):
            if candidate and (openstudio := shutil.which(candidate)):
                bundled = Path(openstudio).resolve().parents[1] / "EnergyPlus" / "energyplus"
                if bundled.is_file():
                    return bundled.resolve()
        from .openstudio import resolve_openstudio
        try:
            bundled = resolve_openstudio().parents[1] / "EnergyPlus" / "energyplus"
            if bundled.is_file():
                return bundled.resolve()
        except FileNotFoundError:
            pass
    return None


def convert_idf(path: Path, executable: Path | None) -> dict:
    if executable is None:
        raise ModelError("Reading IDF requires a matching EnergyPlus CLI. Set ENERGYPLUS_EXE or add energyplus to PATH.")
    with TemporaryDirectory(prefix="agent-idf-") as directory:
        temp = Path(directory)
        source = shutil.copyfile(path, temp / "input.idf")
        result = subprocess.run(
            [str(executable), "--convert-only", str(source)], cwd=temp,
            capture_output=True, text=True, timeout=240, check=False,
        )
        error_log = temp / "eplusout.err"
        log = error_log.read_text(encoding="utf-8", errors="replace") if error_log.is_file() else ""
        converted = temp / "input.epJSON"
        if result.returncode or re.search(r"\*\*\s*(Severe|Fatal)\s*\*\*", log, re.I) or not converted.is_file():
            message = (log or result.stderr or result.stdout).strip()[-1000:]
            raise ModelError(f"EnergyPlus could not convert {path.name}. {message}")
        return read_json(converted)


@lru_cache(maxsize=2)
def _schema(path: Path, modified_ns: int) -> dict:
    return read_json(path).get("properties", {})


def object_fields(schema: dict) -> dict:
    return next(iter(schema.get("patternProperties", {}).values()), {}).get("properties", {})


def version_pair(value: Any) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"[0-9]+", str(value))[:2])


def expose_fields(fields: dict, metadata: dict, references: dict, prefix: str = "", group: int | None = None):
    for key in dict.fromkeys(chain(metadata, fields)):
        if key in {"idf_order", "idf_max_fields", "idf_max_extensible_fields"}:
            continue
        definition = metadata.get(key, {})
        explicit = key in fields and fields[key] not in (None, "")
        value = fields[key] if explicit else definition.get("default")
        field = prefix + key
        if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            item_metadata = definition.get("items", {}).get("properties", {})
            for index, item in enumerate(value):
                yield from expose_fields(item, item_metadata, references, field + ".", index)
            continue
        output = {"field": field, "value": value, "source": "explicit" if explicit else "default" if value is not None else "unset"}
        if group is not None:
            output["group"] = group
        if unit := definition.get("units"):
            output["unit"] = unit
        if isinstance(value, str) and definition.get("object_list"):
            targets = {}
            for group_name in definition["object_list"]:
                for target in references.get((group_name, value.casefold()), ()):
                    targets[target["id"]] = target
            output["references"] = list(targets.values())
        yield output


def read_native(path: Path) -> dict:
    executable = energyplus_executable()
    is_idf = path.suffix.lower() == ".idf"
    payload = convert_idf(path, executable) if is_idf else read_json(path)
    if not payload or any(not isinstance(collection, dict) for collection in payload.values()):
        raise ModelError(f"{path.name} does not contain EnergyPlus objects grouped by type.")
    version = next((obj.get("version_identifier") for obj in payload.get("Version", {}).values() if isinstance(obj, dict)), None)
    schema_path = executable.with_name("Energy+.schema.epJSON") if executable else None
    metadata = _schema(schema_path, schema_path.stat().st_mtime_ns) if schema_path and schema_path.is_file() else {}
    schema_version = object_fields(metadata.get("Version", {})).get("version_identifier", {}).get("default")
    if schema_version is not None and version is not None and version_pair(schema_version) != version_pair(version):
        if is_idf:
            raise ModelError(f"Model requires EnergyPlus {version}, but the selected CLI uses {schema_version}.")
        metadata = {}

    objects = []
    references = defaultdict(list)
    for object_type, collection in payload.items():
        groups = metadata.get(object_type, {}).get("name", {}).get("reference", [])
        for name, fields in collection.items():
            if not isinstance(fields, dict):
                raise ModelError(f"Expected an object for {object_type} {name} in {path.name}.")
            identity = {"id": f"{object_type}/{name}", "type": object_type, "name": name}
            objects.append((identity, fields))
            for group in groups:
                references[group, name.casefold()].append(identity)

    return {
        "version": version,
        "schema_version": str(schema_version) if metadata else None,
        "objects": [
            {**identity, "fields": list(expose_fields(fields, object_fields(metadata.get(identity["type"], {})), references))}
            for identity, fields in objects
        ],
    }
