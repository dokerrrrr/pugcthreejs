"""Test the browser protocol without needing a Chromium binary."""
import base64
from contextlib import nullcontext
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pugc_toolkit import cli_protocol as cli
from pugc_toolkit.camera_motion import render_flight
from pugc_toolkit.rendering import Renderer


class RendererProtocolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import Error
        except ImportError as exc:
            raise unittest.SkipTest("optional playwright dependency is not installed") from exc
        cls.error = Error

    def test_initialization_failure_is_a_resource_diagnostic(self):
        page = Mock()
        page.wait_for_function.side_effect = self.error("missing export")
        with self.assertRaises(cli.CliError) as caught:
            Renderer(page, "http://example.test")
        self.assertEqual(caught.exception.exit_code, cli.RESOURCE)
        self.assertEqual(caught.exception.diagnostic["code"], "render_unavailable")
        page.remove_listener.assert_called_once_with("pageerror", page.on.call_args.args[1])

    def test_bad_frame_protocol_does_not_overwrite_previous_image(self):
        page = Mock()
        renderer = Renderer(page, "http://example.test")
        with TemporaryDirectory() as temporary:
            image = Path(temporary) / "frame.png"
            image.write_bytes(b"previous")
            for returned in ({"png": "?", "stats": {}},
                             {"png": "eA==", "stats": {}},
                             {"png": base64.b64encode(b"\x89PNG\r\n\x1a\n").decode(), "stats": None}):
                with self.subTest(returned=returned):
                    page.evaluate.return_value = returned
                    with self.assertRaises(cli.CliError) as caught:
                        renderer.frame("/scene/0", image, resolution=(192, 108))
                    self.assertEqual(caught.exception.diagnostic["code"], "render_failed")
                    self.assertEqual(image.read_bytes(), b"previous")
            self.assertTrue(page.evaluate.call_args.args[1]["png"])
            page.locator.assert_not_called()

class FlightDiagnosticTest(unittest.TestCase):
    def test_encoders_without_a_video_preserve_the_previous_movie(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "path.json"
            output = path.with_name("flight.mp4")
            output.write_bytes(b"previous")
            pose = {"eye_cm": [0, 0, 1000], "target_cm": [0, 1000, 100]}
            path.write_text(json.dumps({
                "fps": 4, "keyframes": [{"time_s": 0, **pose}, {"time_s": 0.5, **pose}]
            }), encoding="utf-8")
            args = SimpleNamespace(path=path, size=(192, 108), ffmpeg=None, out=output, chromium=None)

            for create_empty in (False, True):
                with self.subTest(create_empty=create_empty):
                    def encode(command, **kwargs):
                        if create_empty:
                            Path(command[-1]).touch()
                        return CompletedProcess(command, 0, "", "")

                    with (patch("pugc_toolkit.camera_motion.shutil.which", return_value="ffmpeg"),
                          patch("pugc_toolkit.camera_motion.renderer", return_value=nullcontext((Mock(), ("/scene/0",)))),
                          patch("pugc_toolkit.camera_motion.subprocess.run", side_effect=encode)):
                        with self.assertRaises(cli.CliError) as caught:
                            render_flight(args, None, inputs=())
                    self.assertEqual(caught.exception.diagnostic["code"], "video_encode_failed")
                    self.assertEqual(output.read_bytes(), b"previous")
                    self.assertEqual(list(path.parent.glob(".pugc-flight-*")), [])

    def test_capture_failure_names_frame_and_preserves_existing_movie(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "path.json"
            output = path.with_name("flight.mp4")
            output.write_bytes(b"previous")
            pose = {"eye_cm": [0, 0, 1000], "target_cm": [0, 1000, 100]}
            path.write_text(json.dumps({
                "fps": 4, "keyframes": [{"time_s": 0, **pose}, {"time_s": 0.5, **pose}]
            }), encoding="utf-8")
            args = SimpleNamespace(path=path, size=(192, 108), ffmpeg=None, out=output, chromium=None)
            render = Mock()
            render.frame.side_effect = [
                {}, cli.CliError(cli.RESOURCE, "render_failed", "WebGL context lost", "Check Chromium.")
            ]
            with patch("pugc_toolkit.camera_motion.shutil.which", return_value="ffmpeg"), patch(
                "pugc_toolkit.camera_motion.renderer", return_value=nullcontext((render, ("/scene/0",)))
            ):
                with self.assertRaises(cli.CliError) as caught:
                    render_flight(args, None, inputs=())
            issue = caught.exception.diagnostic
            self.assertEqual(issue["code"], "render_failed")
            self.assertEqual(issue["path"], str(output))
            self.assertEqual(issue["message"], "Frame 2/3 at 0.250s: WebGL context lost")
            self.assertEqual(output.read_bytes(), b"previous")
            self.assertEqual(list(path.parent.glob(".pugc-flight-*")), [])
