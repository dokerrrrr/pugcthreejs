import json
import importlib.util
import tempfile
import unittest
from pathlib import Path

import benchmark_agent


class FakeEncoding:
    def encode_ordinary(self, text):
        return list(text.split())


class BenchmarkAccountingTests(unittest.TestCase):
    def test_reopened_response_is_counted_twice_and_layers_stay_separate(self):
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "events.jsonl"
            rows = [
                {"kind": "authored", "text": "write code"},
                {"kind": "seen", "text": "large report", "scenario_id": "x"},
                {"kind": "seen", "text": "large report", "scenario_id": "x"},
                {"kind": "cli", "text": "stdout report", "scenario_id": "x"},
                {"kind": "authored", "text": "fix code", "scenario_id": "x", "attempt": True},
                {"kind": "seen", "text": "error output", "scenario_id": "x"},
                {"kind": "seen", "text": "done", "scenario_id": "x", "success": True},
            ]
            log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            report = benchmark_agent.summarize_events(log, FakeEncoding())
        self.assertEqual(report["totals"]["seen"]["events"], 4)
        self.assertEqual(report["totals"]["seen"]["tokens"], 7)
        self.assertEqual(report["totals"]["cli"]["tokens"], 2)
        self.assertEqual(report["totals"]["authored"]["tokens"], 4)
        self.assertEqual(report["successes"], ["x"])
        self.assertEqual(report["totals"]["seen"]["bytes"], len("large reportlarge reporterror outputdone"))

    def test_zero_success_has_no_cost_per_success(self):
        self.assertIsNone(benchmark_agent.cost_per_success(2000, 0))
        self.assertEqual(benchmark_agent.cost_per_success(600, 3), 200)

    def test_scenario_file_is_frozen_five_case_set(self):
        data = json.loads(benchmark_agent.SCENARIOS.read_text(encoding="utf-8"))
        self.assertTrue(data["frozen"])
        self.assertEqual(len(data["scenarios"]), 5)
        self.assertEqual({case["id"] for case in data["scenarios"]},
                         {"select-wall", "place-array", "shift-row", "clear-gate", "pixel-pick"})

    def test_exact_pair_guard_rejects_a_changed_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a", Path(td) / "b"
            for folder in (a, b):
                folder.mkdir()
                (folder / "shape.pugc").write_bytes(b"same-map")
                (folder / "shape.pugc.json").write_bytes(b"same-receipt")
            benchmark_agent.exact_files(a, b, ("shape.pugc", "shape.pugc.json"))
            (b / "shape.pugc.json").write_bytes(b"same-receipt\n")
            with self.assertRaisesRegex(AssertionError, "shape.pugc.json"):
                benchmark_agent.exact_files(a, b, ("shape.pugc", "shape.pugc.json"))

    def test_public_report_omits_private_paths_and_raw_replies(self):
        observation = {"request_sha256": "1" * 64, "stdout_sha256": "2" * 64, "request_bytes": 4,
                       "command": ["/private/work/pugc"], "stdout": "unpublished per-call content",
                       "return_code": 0, "reported_exit_code": 0, "diagnostic_codes": []}
        report = {"scenario_set": "v1", "scenarios_sha256": "0" * 64, "tokenizer": {},
                  "environment": {}, "benchmark_source_revision": "fixed", "wheel_sha256": {},
                  "wheel_source_revisions": {}, "scenarios": [
                      {"id": "select-wall", "status": "failed", "success": False,
                       "failure": {"type": "AssertionError", "message": "/private/raw/path"},
                       "baseline": {"calls": [observation]}}]}
        sanitized = benchmark_agent.public_report(report)
        s = json.dumps(sanitized)
        self.assertNotIn("/private", s)
        self.assertNotIn("unpublished per-call content", s)
        self.assertTrue(sanitized["scenarios"][0]["baseline"]["stdout_sha256"])
        self.assertIsNone(sanitized["authored_tokens"])
        self.assertIsNone(sanitized["exact_billing"])

    @unittest.skipUnless(importlib.util.find_spec("tiktoken"), "optional benchmark extra is not installed")
    def test_optional_tokenizer_contract(self):
        package, encoding = benchmark_agent.get_encoding()
        self.assertEqual(package.__version__, "0.12.0")
        self.assertEqual(benchmark_agent.tokens("hello", encoding), len(encoding.encode_ordinary("hello")))


if __name__ == "__main__":
    unittest.main()
