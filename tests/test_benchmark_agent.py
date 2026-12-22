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

    @unittest.skipUnless(importlib.util.find_spec("tiktoken"), "optional benchmark extra is not installed")
    def test_optional_tokenizer_contract(self):
        package, encoding = benchmark_agent.get_encoding()
        self.assertEqual(package.__version__, "0.12.0")
        self.assertEqual(benchmark_agent.tokens("hello", encoding), len(encoding.encode_ordinary("hello")))


if __name__ == "__main__":
    unittest.main()
