"""Tamper tests on private copies only. No CLI, network, GGUF or generation."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import audit_reports as audit
import cycle
import progress


class TestLedger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = cycle.lines(cycle.STORE / "qwen4.jsonl")
        cls.counts = audit.read(cycle.STORE / "qwen4.tokens.json")

    def test_canonical_prompt(self):
        audit.check_prompts(self.rows, False)
        for key in ("prompt", "error", "text"):
            rows = deepcopy(self.rows)
            failed = next(r for r in rows if not r["ok"] and r["attempt"] == 1)
            failed[key] += "!"
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "Changed prompt"):
                audit.check_prompts(rows, False)

    def test_edit_uses_recovered_design(self):
        rows = deepcopy(self.rows)
        design = next(r for r in rows if r["phase"] == "design" and r["ok"])
        design["evidence"]["B"]["rows"][-1][0] += "-wrong"
        with self.assertRaisesRegex(ValueError, "Changed prompt"):
            audit.check_prompts(rows, False)

    def test_categories_and_count(self):
        for key in ("verified_prompts", "first_input", "repeated_prefix", "retry_rest"):
            changed = dict(self.counts)
            changed[key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.token_counts(self.rows, changed, lambda r: r["attempt"] == 2)

    def test_cli_metadata(self):
        rows = deepcopy(self.rows)
        event = next(r["cli"][0] for r in rows if r["cli"])
        event["reply_sha"] = "truncated"
        with self.assertRaises(ValueError):
            audit.long_text("qwen4", cycle.STORE, rows, True)

    def test_ordered_pair_despite_equal_total(self):
        original = {"cases": [{"seed": 1, "tokens": 7}, {"seed": 2, "tokens": 2}]}
        changed = {"cases": [{"seed": 1, "tokens": 2}, {"seed": 2, "tokens": 7}]}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "summary.json"
            path.write_text(json.dumps(original))
            self.assertEqual(audit.same(path, original), original)
            with self.assertRaisesRegex(ValueError, "Changed report"):
                audit.same(path, changed)

    def test_archive_ignores_live_tail(self):
        raw = (cycle.STORE / "qwen4.jsonl").read_bytes()
        status = progress.inspect("qwen4", raw, b"")
        self.assertIsNone(status["next_key"])
        self.assertEqual(status["attempts"], 46)
        data = audit.long_text("qwen4", cycle.STORE, self.rows, True)
        self.assertEqual((data["attempts"], data["tokens"], data["retries"]), (46, 28868, 21))
        self.assertEqual(data["cli_calls"], sum(len(r["cli"]) for r in self.rows))


if __name__ == "__main__":
    unittest.main()
