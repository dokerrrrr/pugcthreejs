"""Public CLI checks for one-pixel placement source-ref export."""
from hashlib import sha256
from importlib.util import find_spec
import json
import shutil
import unittest
import zlib

from pugc_toolkit.pick_index import publish_frame
import test_integration_cli as integration
from test_pick_index import png


@unittest.skipUnless(shutil.which("openssl"), "Needs OpenSSL to build the fixture PUGC.")
class PixelSourceRefTest(unittest.TestCase):
    cli = integration.IntegrationCliTest.cli

    def setUp(self):
        integration.IntegrationCliTest.setUp(self)
        self.cli("init", "base.json", "--name", "Pixel reference")
        self.cli("place", "base.json", "post", 12005, "--at-cm", 50000, 51000, 1200, "--assembly", "Posts")
        self.cli("build", "base.json", "map.pugc")
        self.map = self.work / "map.pugc"
        self.sidecar = self.map.with_suffix(".pugc.json")
        self.digest = sha256(self.map.read_bytes()).hexdigest()
        self.frame, self.index = self.work / "frame.png", self.work / "frame.pick"
        self.capture()

    def capture(self, *, codes=(3, 0), digest=None, project=False):
        manifest = {"pugc_sha256": None if project else digest or self.digest,
                    "project_sha256": "1" * 64 if project else None,
                    "instances": [{"id": "post", "objectId": 12005}]}
        publish_frame(self.frame, self.index, png=png((20, 30, 40), (2, 1)), resolution=(2, 1),
                      pixels=None if codes is None else zlib.compress(
                          b"".join(code.to_bytes(3, "little") for code in codes)), manifest=manifest)

    def pick(self, output, *other, x=0, code=0, use_map=True, frame=None):
        return self.cli("pick", self.index, "--frame", frame or self.frame,
                        *(("--map", self.map) if use_map else ()), "--pixel", x, 0,
                        "--source-ref-out", output, *other, code=code)

    def test_pixel_hit_exports_exact_ref_and_resolves_after_import(self):
        output = self.work / "source.json"
        result = self.pick(output)
        reference = json.loads(output.read_bytes())
        self.assertEqual(reference, result["data"]["source_ref"])
        self.assertEqual(reference, {"pugc_sha256": self.digest, "record_index": 0})
        self.assertEqual(result["artifacts"]["source_ref"], str(output))
        self.cli("import", self.map, "imported.json")
        placement = self.cli("inspect", "imported.json", "--source-ref", output)["data"]
        self.assertEqual(placement["rows"][0][placement["columns"].index("id")], "post")
        old = output.read_bytes()
        self.pick(output, code=64)
        self.assertEqual(output.read_bytes(), old)

    def test_no_export_for_miss_stale_partial_project_or_alias(self):
        output = self.work / "never.json"
        self.pick(output, x=1, code=64)
        self.pick(output, "--expect-camera-sha256", "2" * 64, code=2)
        other_frame = self.work / "derived.png"
        other_frame.write_bytes(self.frame.read_bytes() + b"modified")
        self.pick(output, frame=other_frame, code=2)
        self.capture(codes=None)
        self.pick(output, code=4)
        self.capture(project=True)
        self.pick(output, code=64, use_map=False)
        self.capture(digest="2" * 64)
        self.pick(output, code=2)
        self.assertFalse(output.exists())
        self.capture()
        for protected in (self.map, self.sidecar, self.index, self.frame):
            with self.subTest(protected=protected.name):
                old = protected.read_bytes()
                self.pick(protected, code=5)
                self.assertEqual(protected.read_bytes(), old)

    @unittest.skipUnless(find_spec("PIL"), "Needs Pillow for the sheet fixture.")
    def test_contact_sheet_export_requires_one_unambiguous_panel(self):
        from PIL import Image

        from pugc_toolkit.frame_annotation import write_sheet

        camera = "3" * 64
        publish_frame(self.frame, self.index, png=png((20, 30, 40), (2, 1)), resolution=(2, 1),
                      pixels=zlib.compress(bytes((3, 0, 0, 0, 0, 0))),
                      manifest={"pugc_sha256": self.digest, "project_sha256": None,
                                "instances": [{"id": "post", "objectId": 12005}]},
                      observation={"camera_sha256": camera})
        sheet, panel_map = self.work / "sheet.png", self.work / "sheet.panels.json"
        row = {"rect_px": [0, 0, 2, 1], "scale": 1, "frame": self.frame.name, "index": self.index.name,
               "frame_sha256": sha256(self.frame.read_bytes()).hexdigest(),
               "index_sha256": sha256(self.index.read_bytes()).hexdigest(),
               "camera_sha256": camera, "view": "iso"}
        meta = {"schema": 1, "pugc_sha256": self.digest, "panels": [row]}
        args = ("pick", panel_map, "--frame", sheet, "--map", self.map, "--pixel", 0, 0,
                "--contact-sheet", "--source-ref-out")
        image = Image.new("RGB", (2, 1))
        write_sheet(image, sheet, panel_map, meta)
        ok = self.cli(*args, "panel-ref.json")
        self.assertEqual(ok["data"]["panel"], "iso")
        self.assertEqual(json.loads((self.work / "panel-ref.json").read_bytes()), ok["data"]["source_ref"])
        write_sheet(image, sheet, panel_map, {**meta, "panels": [row, {**row, "view": "top"}]})
        bad = self.cli(*args, "ambiguous.json", code=1)
        self.assertIn("more than one panel", bad["diagnostics"][0]["message"])
        self.assertFalse((self.work / "ambiguous.json").exists())
