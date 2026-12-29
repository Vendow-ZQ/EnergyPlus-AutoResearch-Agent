import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from agent.energyplus import catalog


class CatalogPreferenceTest(unittest.TestCase):
    def test_successor_is_scoped_to_building_and_keeps_frozen_identity(self):
        with TemporaryDirectory() as root, patch.object(catalog, "MODEL_ROOT", Path(root)):
            for model, version in (("a", "old"), ("b", "old"), ("a", "new")):
                folder = Path(root) / model / version
                folder.mkdir(parents=True)
                (folder / "seed.osw").write_text("{}")
                manifest = dict(entry="seed.osw", preferred_experiment_baseline=True)
                if version == "new":
                    manifest["supersedes"] = "old"
                (folder / "manifest.json").write_text(json.dumps(manifest))
            rows = catalog.list_models()["models"]
            self.assertEqual({(r["model_id"], r["revision"]) for r in rows
                              if r.get("preferred_experiment_baseline")}, {("a", "new"), ("b", "old")})
            old = catalog.get_model("a", "old")
            self.assertTrue(old.manifest["preferred_experiment_baseline"])
            self.assertNotIn("preferred_experiment_baseline", old.describe())
