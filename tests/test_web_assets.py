"""Verify package assets and the URL consumed by headless Chromium."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from pugc_toolkit import cli_protocol as cli
from pugc_toolkit.web_assets import STATIC, load_web_bundle, web_bundle_available
from pugc_toolkit.web_service import SceneStore, background_server


class TestWebAssets(unittest.TestCase):
    def test_verified_bytes_are_served_as_a_javascript_module(self):
        manifest = json.loads((STATIC / "bundle.json").read_text(encoding="utf-8"))
        self.assertFalse((STATIC / "render.js").exists())
        self.assertTrue(web_bundle_available())
        with background_server(SceneStore()) as endpoint, urlopen(f"{endpoint}/render.js", timeout=2) as response:
            self.assertIn(response.headers.get_content_type(), {"text/javascript", "application/javascript"})
            source = response.read()
            self.assertEqual(len(source), manifest["size"])
            self.assertEqual(sha256(source).hexdigest(), manifest["sha256"])

    def test_missing_part_has_actionable_diagnostic(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary) / "package"
            shutil.copytree(STATIC, directory)
            missing = directory / "render.js.gz.00"
            missing.unlink()
            with patch("pugc_toolkit.web_assets.STATIC", directory):
                self.assertFalse(web_bundle_available())
                with self.assertRaises(cli.CliError) as caught, background_server(SceneStore()):
                    self.fail("A partially installed bundle must not start a rendering server")
            issue = caught.exception
            self.assertEqual(issue.exit_code, cli.RESOURCE)
            self.assertEqual(issue.diagnostic["code"], "web_assets_missing")
            self.assertEqual(issue.diagnostic["path"], str(missing))
            self.assertIn("reinstall", issue.diagnostic["action"])

    def test_corrupted_part_and_invalid_manifest_are_rejected(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary) / "package"
            shutil.copytree(STATIC, directory)
            part = directory / "render.js.gz.00"
            content = part.read_bytes()
            part.write_bytes(bytes([content[0] ^ 1]) + content[1:])
            with self.assertRaises(cli.CliError) as corrupt:
                load_web_bundle(directory)
            self.assertEqual(corrupt.exception.diagnostic["code"], "web_assets_invalid")
            self.assertIn("SHA-256", str(corrupt.exception))
            part.write_bytes(content)
            manifest_path = directory / "bundle.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(cli.CliError) as invalid:
                load_web_bundle(directory)
            self.assertEqual(invalid.exception.diagnostic["code"], "web_assets_invalid")
            self.assertIn("bundle.json", str(invalid.exception))
