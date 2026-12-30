"""No model download: verify frozen labels, independent evidence, and the release gate."""
import base64
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks" / "atlas_search"


def load(name):
    spec = importlib.util.spec_from_file_location("atlas79_" + name, BENCH / (name + ".py"))
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


runner = load("run")


class FixedBenchmark(unittest.TestCase):
    def test_frozen_cases_have_real_photos_negative_variants_and_four_tasks(self):
        cases, _ = runner.verify_corpus()
        expanded = list(runner.expand(cases))
        self.assertEqual(len(expanded), 86)
        self.assertEqual(sum(c["source"]=="commons_photo" and bool(c["accept"])
                             for c in expanded if "source" in c), 5)
        self.assertEqual({c["track"] for c in expanded}, {"identity","description","reuse","patch","photo","negative"})
        self.assertEqual({c["language"] for c in expanded if c["track"]=="description"}, {"ru","en"})
        self.assertTrue(any("require_stretch_warning" in c for c in expanded))

    def test_evidence_is_independent_of_fit_receipt(self):
        p, m, _, g = runner.read_catalog(ROOT)
        good = {"objectId":16087,"side":"+x","warnings":[],
                "fit":{"scale":[1,1,1],"size_cm":[27.893,91.399,91.903],
                       "center_void_cm":[10000,10000]}}
        case = {"request":{"min_opening_cm":[40,40]}}
        self.assertEqual(runner.violations(case,good,p,m,g),[])
        wrong = {**good, "side":"-y"}
        self.assertIn("sampled_opening",runner.violations(case,wrong,p,m,g))

    def test_a_solid_block_cannot_claim_a_through_hole(self):
        mask = bytearray([255] * (48*48))
        self.assertFalse(runner.opens(base64.b64encode(mask),100,100,[32,32]))
        for y in range(11,37):
            mask[y*48+11:y*48+37] = bytes(26)
        self.assertTrue(runner.opens(base64.b64encode(mask),100,100,[32,32]))
        self.assertFalse(runner.opens(base64.b64encode(mask),100,100,[60,60]))

    def test_gate_rejects_a_gain_with_a_single_unsafe_return(self):
        hit = {"key":"q1/en","scenario":"q1","split":"heldout","track":"description",
               "source":None,"language":"en","whitelist":False,"positive":True,"diagnostic":None,
               "placement_fields":[],"blind_leaks":[],"latency_ms":1.0,
               "rows":[],"first_acceptable_rank":None,"distinct_families":0,"acceptable_families":0}
        improved = {**hit,"rows":[{"violations":["scale_range"]}],"first_acceptable_rank":1,
                    "distinct_families":1,"acceptable_families":1}
        def wrap(r):
            rows = [r, {**hit,"key":"q2/en","scenario":"q2","track":"reuse"},
                    {**hit,"key":"q3/en","scenario":"q3","track":"patch"}]
            return {"rows":rows,"summary":runner.summaries(rows)}
        out = runner.gate(wrap(hit),wrap(improved))
        self.assertFalse(out["passes_fixed_gate"])
        self.assertFalse(out["checks"]["zero_hard_violations_and_negative_returns"])

    def test_scope_and_geometry_pool_do_not_drop_feasible_ids_after_24(self):
        from pugc_toolkit import atlas_retrieval
        ids = sorted(map(int,atlas_retrieval.native.index()[0]["rows"]))[-51:]
        pool = list(atlas_retrieval.geometry_pool(ids,{},None))
        self.assertEqual({r["objectId"] for r in pool},set(ids))
        self.assertEqual(len(pool),len(ids))

    def test_blind_result_strips_material_and_identity_without_mutating_cache(self):
        from pugc_toolkit import atlas_retrieval
        raw = {"name":"native","identity":"identity","category":"test",
               "fit":{"scale":[1,1,1],"patch":{"material":"name","size":[1,2]}}}
        clean = atlas_retrieval.blind(raw)
        self.assertEqual(runner.keys_below(clean,runner.BLIND_FIELDS),set())
        self.assertEqual(raw["fit"]["patch"]["material"],"name")

    def test_lexical_normalization_is_bilingual_and_understands_local_negation(self):
        from pugc_toolkit.atlas_retrieval import query_features
        ru,no,_ = query_features("винтовые ступени, но без дерева")
        en,no_en,_ = query_features("helical staircase without timber")
        self.assertTrue({"@spiral","@stairs"}.issubset(ru & en))
        self.assertNotIn("@timber",en)
        self.assertIn("@timber",no_en)
        self.assertNotIn("дерев",ru)
        self.assertTrue(no)

    def test_compiled_alias_lookup_matches_the_exhaustive_definition(self):
        from pugc_toolkit.atlas_retrieval import ALIASES, stem, token_concepts, words
        fixture,_=runner.verify_corpus()
        all_words=set()
        for row in fixture["cases"]:
            for text in row.get("prompts",{}).values():
                all_words.update(words(text))
        for t in all_words:
            expected={k for k,alts in ALIASES.items()
                      if any(t.startswith(a) if prefix else t==a or stem(t)==stem(a) for a,prefix in alts)}
            self.assertEqual(token_concepts(t),expected,t)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "optional Pillow")
    def test_photo_view_uses_alpha_and_measured_color_not_preview_rgb(self):
        from unittest.mock import patch
        from PIL import Image
        exp = load("photo_experiment")
        orig=exp.atlas_sheet.tile
        data,profile=exp.native.index()
        zero_known={"rows":{"12041":{**data["rows"]["12041"],
                         "faces":{side:{**f,"known":0} for side,f in data["rows"]["12041"]["faces"].items()}}}}
        def recolor(*args):
            photo = orig(*args)
            tinted = Image.new("RGBA",photo.size,"#ff00af")
            tinted.putalpha(photo.getchannel("A"))
            return tinted
        exp.catalogue.cache_clear()
        try:
            with patch.object(exp.native,"index",return_value=(zero_known,profile)):
                first=exp.catalogue()[12041]
                self.assertEqual(first[1],[])
                with patch.object(exp.atlas_sheet,"tile",recolor):
                    exp.catalogue.cache_clear()
                    self.assertEqual(first,exp.catalogue()[12041])
        finally:
            exp.catalogue.cache_clear()

    def test_default_cli_fallback_improves_text_and_classic_switch_retains_behavior(self):
        import json
        import subprocess
        import sys
        prompt = "A freight vessel component with corrugated walls and closed doors"
        cmd = [sys.executable,"-m","pugc_toolkit","--json","atlas","find",prompt,"--single"]
        new = json.loads(subprocess.check_output(cmd,cwd=ROOT))["data"]
        classic = json.loads(subprocess.check_output([*cmd,"--atlas-engine","classic"],cwd=ROOT))["data"]
        ids = {r["objectId"] for r in new["results"]}
        self.assertTrue(ids & {16058,16061,16062})
        self.assertNotEqual(new["results"],classic["results"])
        self.assertIn("deterministic_bilingual_terms",new["retrieval_evidence"])

    def test_production_photo_does_not_use_experimental_retrieval(self):
        import inspect
        from pugc_toolkit import atlas_cli, atlas_retrieval
        self.assertNotIn("photo_experiment",inspect.getsource(atlas_cli))
        self.assertNotIn("photo_experiment",inspect.getsource(atlas_retrieval))


if __name__ == "__main__":
    unittest.main()
