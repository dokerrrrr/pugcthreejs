import unittest

from tools.verify_corpus_v2 import Difference, cost, digest, gallery_geometry, same, verify_pair


class CorpusOracleTests(unittest.TestCase):
    def test_no_success_has_undefined_cost(self):
        rows = {("A", "T", 1): {"author": "A", "ok": False, "cli": [], "prompt": "Тест", "answer": "код",
                                 "author_source": "код автора", "feedback": "Нет!"}}
        result = cost(rows)
        self.assertEqual(result["successful_chains_denominator"], 0)
        self.assertIsNone(result["author_exchange_per_success"])
        self.assertEqual(result["author_exchange_numerator"], len("Тесткод автораНет!".encode()))
        self.assertEqual(result["separately_recorded_mechanical_expansion"], len("код".encode()))
        self.assertIsNone(result["exact_billing"])

    def test_first_changed_character(self):
        a = "я" * 200
        with self.assertRaises(Difference) as result:
            same("card", a, a[:130] + "ё" + a[131:])
        self.assertEqual(result.exception.detail["field"], "card@character:130")
        self.assertIn("ё", result.exception.detail["actual"])

    def test_foreign_id_is_located_before_receipt_hash(self):
        import json
        binary = b"fixture"
        row = {"schema": 2, "pugc_sha256": digest(binary), "instances": [{"id": "foreign"}]}
        reference = {"schema": 2, "pugc_sha256": digest(binary), "instances": [{"id": "expected"}]}
        with self.assertRaises(Difference) as result:
            verify_pair("fixture", binary, json.dumps(row).encode(), {"n": 1}, reference)
        self.assertEqual(result.exception.detail["field"], "fixture.receipt.instances[0].id")

    def test_independent_semantic_check_flags_missing_correction(self):
        project = {"instances": [{"id": "standing", "objectId": 12088,
                                  "spawnTransform": {"translation": {"x": 39200, "y": 51400, "z": 1058.59375}}}]}
        expected = {"objects": 1, "ids": {"2.high": "standing"}}
        with self.assertRaises(Difference) as result:
            gallery_geometry("fixture", project, expected)
        self.assertEqual(result.exception.detail["field"], "fixture.2.high.exception.x")
        self.assertEqual(result.exception.detail["expected"], 39230)


if __name__ == "__main__":
    unittest.main()
