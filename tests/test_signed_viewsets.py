from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase

from pugc_toolkit import cli_protocol as cli
from pugc_toolkit.signed_viewsets import _json_sha, read_spec

FIXTURE = Path(__file__).parents[1] / "examples/signed_viewsets/cameras.json"


class ViewsetSpecTest(TestCase):
    def setUp(self):
        self.spec = json.loads(FIXTURE.read_bytes())

    def test_archived_camera_contract_reopens_identically(self):
        spec, records = read_spec(self.spec)
        roundtripped, rebuilt = read_spec(json.loads(json.dumps(spec)))
        self.assertEqual(spec, roundtripped)
        self.assertEqual(_json_sha(records), _json_sha(rebuilt))
        self.assertEqual([records[slot]["type"] for slot in ("plan", "axon", "eye")], ["ORTHO", "ORTHO", "PERSP"])
        defaults = deepcopy(self.spec)
        defaults["cameras"]["eye"].pop("clip_cm")
        saved, once = read_spec(defaults)
        _, twice = read_spec(saved)
        self.assertEqual(once, twice)

    def test_wrong_slot_and_wrong_eye_height_refused(self):
        for slot, patch in [("eye", {"eye_height_cm": 150}), ("plan", {"eye_cm": [50301, 51000, 3700]}),
                            ("axon", {"eye_cm": [50300, 51000, 3700]})]:
            with self.subTest(slot=slot), self.assertRaises(cli.CliError) as raised:
                spec = deepcopy(self.spec)
                spec["cameras"][slot].update(patch)
                read_spec(spec)
            self.assertEqual(raised.exception.diagnostic["code"], "viewset_projection_mismatch")

    def test_render_settings_and_extent_must_be_explict(self):
        for patch in ({"resolution": [640, True]}, {"render_profile": {"style": "diagnostic"}}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                read_spec({**self.spec, **patch})
