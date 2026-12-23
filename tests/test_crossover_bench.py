"""Check experimental registration and numeric outcomes without needing render dependencies."""
import importlib.util
import json
from pathlib import Path
import unittest

HERE=Path(__file__).resolve().parents[1]/"benchmarks/crossover"
spec=importlib.util.spec_from_file_location("repeat_pilot_bench",HERE/"repeat_pilot.py")
pilot=importlib.util.module_from_spec(spec);spec.loader.exec_module(pilot)
spec=importlib.util.spec_from_file_location("scale_bench",HERE/"scale.py")
scale=importlib.util.module_from_spec(spec);spec.loader.exec_module(scale)
class CrossoverControls(unittest.TestCase):
    def test_registered_control_does_not_drift(self):
        expected=json.loads((HERE/"registered.json").read_bytes())
        sole=lambda x:json.loads(pilot.canonical(x))
        self.assertEqual(sole(pilot.register()),expected)
        for case in pilot.CONDITIONS:
            for arm in ("main","repeat"):
                self.assertEqual(sum((arm,case) in sched for sched in pilot.ASSIGN.values()),2)
        for author,sched in pilot.ASSIGN.items():
            self.assertEqual(len(set(a for a,c in sched)),2)
            self.assertEqual(len(set(c for a,c in sched)),2)
    def test_expected_explicit_positions(self):
        cove={k:(pos,quat,scale) for k,parent,pos,quat,scale in pilot.expected(pilot.CONDITIONS["cove"])}
        lane={k:(pos,quat,scale) for k,parent,pos,quat,scale in pilot.expected(pilot.CONDITIONS["lane"])}
        self.assertEqual(len(cove),30);self.assertEqual(len(lane),27)
        self.assertEqual(cove["cove-7/shade"][0][-1],1450)
        self.assertEqual(lane["lane-2/shade"][0],[50780,51070,1321])
        self.assertEqual(lane["lane-5/shade"][0],[51430,51000,1407])
        self.assertNotIn("lane-6/shade",lane)
    def test_nearest_rank_function(self):
        self.assertEqual(scale.percentile([5,1,4,2,3],.50),3)
        self.assertEqual(scale.percentile([5,1,4,2,3],.95),5)
