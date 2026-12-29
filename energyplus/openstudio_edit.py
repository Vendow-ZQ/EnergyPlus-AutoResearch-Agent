"""Run an isolated OpenStudio SDK edit and publish the edited seed on success."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..workspace import command_environment
from .openstudio import resolve_openstudio
from .catalog import ModelError, read_json


def edit_seed(seed, script, values):
    with TemporaryDirectory(prefix=".osm-edit-", dir=seed.parent) as directory:
        root = Path(directory)
        request, result, output = root / "request.json", root / "result.json", root / "candidate.osm"
        request.write_text(json.dumps(values), encoding="utf-8")
        command = [str(resolve_openstudio()), "execute_ruby_script", str(Path(__file__).with_name(script)),
                   str(seed), str(output), str(request), str(result)]
        # A whole-building run can create hundreds of individual surfaces.
        timeout = 1200 if script == "add_window_overhang.rb" and "windows" in values else 240
        try:
            process = subprocess.run(command, cwd=root, env=command_environment(), capture_output=True,
                                     text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as error:
            raise ModelError(f"OpenStudio SDK edit exceeded {timeout} seconds.") from error
        if process.returncode or not result.is_file():
            raise ModelError(f"OpenStudio SDK edit failed. {(process.stderr or process.stdout).strip()[-750:]}")
        receipt = read_json(result)
        if "error" in receipt:
            raise ModelError(receipt["error"])
        if output.is_file():
            output.replace(seed)
        elif receipt.get("status") != "unchanged":
            raise ModelError("OpenStudio SDK edit did not produce a candidate.")
        return receipt
