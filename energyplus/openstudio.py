"""Read OSM objects with the installed OpenStudio SDK."""

import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..workspace import AGENT_ROOT, command_environment
from .catalog import ModelError, read_json


def resolve_openstudio() -> Path:
    """Locate the OpenStudio CLI used to run or inspect simulations."""
    if requested := os.environ.get("OPENSTUDIO_CLI"):
        candidate = Path(shutil.which(requested) or requested).expanduser().resolve()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
        raise FileNotFoundError(f"OpenStudio CLI is not executable: {candidate}")

    candidates = [AGENT_ROOT / ".tools/openstudio-3.11.0/bin/openstudio"]
    # A Dissertation checkout shares its local CLI with the Agent submodule.
    if (AGENT_ROOT.parent / "scripts/modeling/run_preserving_history.py").is_file():
        candidates.append(AGENT_ROOT.parent / ".tools/openstudio-3.11.0/bin/openstudio")
    if found := shutil.which("openstudio"):
        candidates.append(Path(found))
    for pattern in ("OpenStudioApplication-*/OpenStudioApp.app/Contents/MacOS/openstudio", "OpenStudio-*/bin/openstudio"):
        candidates.extend(sorted(Path("/Applications").glob(pattern), reverse=True))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
    raise FileNotFoundError("OpenStudio CLI not found. Set OPENSTUDIO_CLI or add openstudio to PATH.")

def read_osm(path: Path) -> dict:
    try:
        executable = str(resolve_openstudio())
    except FileNotFoundError as error:
        raise ModelError(str(error)) from error
    script = Path(__file__).with_name("read_osm.rb")
    with TemporaryDirectory(prefix="agent-osm-") as directory:
        output = Path(directory) / "model.json"
        result = subprocess.run(
            [executable, "execute_ruby_script", str(script), str(path), str(output)],
            cwd=directory,
            env=command_environment(),
            capture_output=True,
            text=True,
            timeout=1200 if path.stat().st_size > 5_000_000 else 240,
            check=False,
        )
        if result.returncode or not output.is_file():
            message = (result.stderr or result.stdout).strip()[-1000:]
            raise ModelError(f"OpenStudio could not read {path.name}. {message}")
        return read_json(output)
