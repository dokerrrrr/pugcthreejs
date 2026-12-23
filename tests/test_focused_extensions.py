"""Schema discovery must not break when another feature grows the contract."""
import json
import unittest
from unittest.mock import patch

from pugc_toolkit import schema_cli

class ExtensionSchemaTest(unittest.TestCase):
    def test_unknown_feature_still_shows_required_without_guessing(self):
        item = {"type":"object","required":["id","type","asset"],"properties":{
            "id":{"type":"string"},"type":{"const":"new_check"},"asset":{"type":"string"}}}
        schema = {"$defs":{"checks":{"items":{"oneOf":[item]}}}}
        with patch.object(schema_cli, "contract", return_value=schema):
            payload = schema_cli.focused("verify", check="new_check")["data"]
        self.assertEqual(payload["required"], {"id":"string","asset":"string"})
        self.assertNotIn("example", payload)
        self.assertEqual(payload["example_status"], "no_curated_example")
