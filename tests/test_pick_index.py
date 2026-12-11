"""Test failure handling for a PNG and its independently replaceable index."""
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from pugc_toolkit import cli_protocol as cli
from pugc_toolkit.pick_index import PNG_SIGNATURE, pick, publish_frame
from pugc_toolkit.ugc_storage import atomic_write


def png(color):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes((0, *color)))) + chunk(b"IEND", b""))


class PickPublicationTest(unittest.TestCase):
    def test_interruption_leaves_pair_with_explicit_hash_mismatch(self):
        work = Path(self.enterContext(TemporaryDirectory()))
        frame, index = work / "frame.png", work / "frame.pick"
        manifest = {"pugc_sha256": "0" * 64, "project_sha256": None,
                    "instances": [{"id": "post", "objectId": 12005}]}
        opts = {"resolution": (1, 1), "manifest": manifest}
        color_frame = png((0, 0, 0))
        publish_frame(frame, index, png=color_frame, pixels=zlib.compress(bytes((0, 0, 0))), **opts)
        self.assertEqual(pick(index, frame, 0, 0)["data"]["kind"], "background")
        original_index = index.read_bytes()

        def interrupt(path, data):
            if path == index:
                raise OSError("interrupted after PNG replacement")
            atomic_write(path, data)

        # Identical pixels can show different instances after an edit.
        new_ids = zlib.compress(bytes((3, 0, 0)))
        with patch("pugc_toolkit.pick_index.atomic_write", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "after PNG"):
                publish_frame(frame, index, png=color_frame, pixels=new_ids, **opts)
        self.assertEqual(index.read_bytes(), original_index)
        with self.assertRaises(cli.CliError) as caught:
            pick(index, frame, 0, 0)
        self.assertEqual(caught.exception.diagnostic["code"], "pick_frame_mismatch")
        self.assertNotEqual(caught.exception.diagnostic["expected_sha256"],
                            caught.exception.diagnostic["current_sha256"])
        publish_frame(frame, index, png=color_frame, pixels=new_ids, **opts)
        self.assertEqual(pick(index, frame, 0, 0)["data"]["source_ref"]["record_index"], 0)
