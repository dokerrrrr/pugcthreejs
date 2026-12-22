"""Experimental converter tests only. No add_rows production CLI operation is registered."""
import importlib.util
import json
from pathlib import Path
import unittest

path=Path(__file__).resolve().parents[1]/"benchmarks/irregular_rows/arms.py"
spec=importlib.util.spec_from_file_location("row_benchmark_arms",path)
arms=importlib.util.module_from_spec(spec);spec.loader.exec_module(arms)

class ExperimentalRows(unittest.TestCase):
    def test_independent_inputs_and_reordered_columns(self):
        rs=arms.rows(12);primary=arms.lower_python(arms.mini(rs))
        document=json.loads(arms.table_payload(rs));table=document[0]
        self.assertEqual(arms.lower_table(arms.mini(document)),primary)
        table["columns"].reverse();table["rows"]=[r[::-1] for r in table["rows"]]
        self.assertEqual(arms.lower_table(arms.mini(document)),primary)
        self.assertEqual(primary[7]["fields"]["assembly"],"Двор")

    def test_faults_have_concrete_source_addresses(self):
        def check(err,fn,source):
            with self.assertRaises(arms.BadRow) as ex:fn(source)
            self.assertEqual(ex.exception.diagnostic,err)
        rs=arms.rows(48);rs[24][4]=[1,1]
        err={"row":24,"column":"scale","code":"three_finite_numbers"}
        check(err,arms.lower_table,arms.table_payload(rs));check(err,arms.lower_python,arms.mini(rs))
        rs=arms.rows(12);rs[7][0]=rs[0][0]
        check({"row":7,"column":"id","code":"invalid_or_duplicate_id"},arms.lower_table,arms.table_payload(rs))
        rs=arms.rows(12);rs[3].pop()
        check({"row":3,"column":"row","code":"wrong_length"},arms.lower_table,arms.table_payload(rs))

    def test_refuse_duplicate_keys_or_ambiguous_defaults(self):
        text=arms.table_payload(arms.rows(12))
        with self.assertRaises(arms.BadRow) as err:arms.lower_table(text.replace('"assembly":"Двор"','"assembly":"A","assembly":"B"'))
        self.assertEqual(err.exception.diagnostic["code"],"duplicate_key")
        doc=json.loads(text);doc[0]["defaults"]["yaw_deg"]=0
        with self.assertRaises(arms.BadRow) as err:arms.lower_table(arms.mini(doc))
        self.assertEqual(err.exception.diagnostic["code"],"field_conflict")
