"""Run a real geometry-only SDK check on an unseen rotated and translated facade."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase

from agent.energyplus.catalog import ModelRevision, ModelError
from agent.energyplus.openstudio import resolve_openstudio
from agent.energyplus import window_shading as shade


class UnregisteredFacade(TestCase):
    def test_unseen_model(self):
        script = Path(__file__).with_name("shade_fixture.rb")
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            model = ModelRevision(root,root/"unknown.osw",{})
            model.entry.write_text('{"seed_file":"plain.osm","steps":[]}')
            def translate(name):
                subprocess.run([resolve_openstudio(),"execute_ruby_script",script,root/(name+".osm"),root/(name+".idf")],
                               cwd=root,check=True,capture_output=True)
            translate("plain")
            items = list(shade.whole_building_options(model))
            self.assertEqual(len(items),9)
            for item in items:
                self.assertEqual(item["target"]["opening_count"],2)
                self.assertEqual(item["target"]["count"],3)
                shade.prepare(model,item,legacy=False)
            item = next(o for o in items if o["id"] == "shade-v1-box-600")
            prepared = shade.prepare(model,item,legacy=False)
            self.assertEqual(len(prepared["windows"]),7)
            shutil.copyfile(root/"plain.osm",root/"edited.osm")
            receipt = shade.apply(root/"edited.osm",prepared)
            translate("edited")
            for ext in ("osm","idf"):
                args = root/("plain."+ext),root/("edited."+ext),prepared,receipt
                self.assertEqual(shade.verify(*args)["target_count"],3)
            receipt["windows"].pop()
            with self.assertRaises(ModelError):
                shade.verify(*args)
