"""Numeric controls and public-CLI acceptance for bounded assembly layouts."""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from pugc_toolkit.repeat_layout import plan

ROOT = Path(__file__).resolve().parents[1]
PARTS = [{"id": key, "fields": {"objectId":12005,"at_cm":point, **({"scale":[5,1,.5]} if key=="cap" else {})}}
         for key, point in (("left",[-200,0,0]),("right",[200,0,0]),("cap",[0,0,250]))]
NAMES = {"frame":{p["id"] for p in PARTS}, "odd":{"left","right","cap"}}
RING = {"op":"repeat","id":"arc","assembly":"frame","ring":{"center_cm":[50000,51000,1200],"radius_cm":1800,"count":24},
        "align":"tangent"}


class RepeatPlan(unittest.TestCase):
    def test_open_reverse_single_closed_stations(self):
        _, rows, _ = plan(RING, NAMES)
        self.assertEqual([r[4]["angle_deg"] for r in rows], [15*i for i in range(24)])
        self.assertEqual(rows[0][2], [51800,51000,1200])
        self.assertEqual(rows[6][2], [50000,52800,1200])
        for count, angles in ((3, [45,0,-45]), (1,[45])):
            _, group, _ = plan({**RING, "ring":{**RING["ring"],"count":count,"start_deg":45,"sweep_deg":-90},
                                "yaw_deg":12}, NAMES)
            self.assertEqual([r[4]["angle_deg"] for r in group], angles)
            self.assertEqual([r[3] for r in group], [a-90+12 for a in angles])

    def test_path_incoming_cap_outgoing_corner_and_stable_variants(self):
        op = {"op":"repeat","id":"row","assembly":"frame","variants":["frame","odd"],
              "path":{"points_cm":[[0,0,10],[100,0,20],[100,115,43]],"step_cm":50},"lateral_cm":10}
        _, rows, _ = plan(op, NAMES)
        self.assertEqual([r[2] for r in rows], [[0,10,10],[50,10,15],[90,0,20],[90,50,30],[90,100,40]])
        self.assertEqual([r[3] for r in rows], [0,0,90,90,90])
        _, sparse, _ = plan({**op, "skip":[1,3]}, NAMES)
        self.assertEqual([r[:2] for r in sparse], [(0,"frame"),(2,"frame"),(4,"frame")])
        with self.assertRaises(ValueError):
            plan({**op,"path":{"points_cm":[[0,0,0],[50,0,0],[0,0,0]],"step_cm":20}},NAMES)
        with self.assertRaises(ValueError):
            plan({**op,"path":{"points_cm":[[0,0,0],[0,0,5]],"step_cm":20}}, NAMES)

    def test_profile_before_skip_and_ambiguous_refusal(self):
        for center in (140,100):
            curve={"part":"cap","field":"offset_z_cm","keys":[[0,0],[2,center],[4,0]]}
            op={**RING,"ring":{**RING["ring"],"count":5},"profile":curve}
            self.assertEqual([r[-1] for r in plan(op,NAMES)[1]], [0,center/2,center,center/2,0])
            self.assertEqual([r[-1] for r in plan({**op,"skip":[1,3]},NAMES)[1]], [0,center,0])
        for bad in ({**RING,"path":{"points_cm":[],"step_cm":2}},
                    {**RING,"ring":{**RING["ring"],"radius_cm":0}},
                    {**RING,"profile":{**curve,"keys":[[0,0],[2,3]]}},
                    {**RING,"skip":[1,1]}, {**RING,"variants":["missing"]}):
            with self.assertRaises(ValueError): plan(bad,NAMES)

    def test_two_public_cli_runs_exact_explicit_controls_and_addressed_edit(self):
        from pugc_toolkit.pugc_codec import read_game  # use the toolkit's published reader, do not normalize rows
        with TemporaryDirectory() as temp:
            work=Path(temp)
            def cli(*args, obj=None, code=0):
                launcher=os.environ.get("PUGC_REPEAT_EXE")
                command=[launcher] if launcher else [sys.executable,"-B","-m","pugc_toolkit"]
                env=dict(os.environ)
                if not launcher:
                    env["PYTHONPATH"]=str(ROOT)
                p=subprocess.run([*command,"--json",*map(str,args)],input=json.dumps(obj), env=env, cwd=work,
                                 capture_output=True,text=True,timeout=35)
                self.assertEqual(p.returncode,code,p.stdout+p.stderr)
                result=json.loads(p.stdout)
                self.assertEqual(result["exit_code"],code)
                return result
            revision=cli("init","base.json","--name","Arc")["data"]["project_sha256"]
            base={"schema":1,"base_sha256":revision,"assemblies":{"frame":PARTS}}
            recipe={**base,"operations":[RING]}
            normal=[]
            for i in range(24):
                a=15*i; theta=math.radians(a)
                normal.append({"op":"place_assembly","id":f"arc-{i}","assembly":"frame",
                               "at_cm":[50000+1800*math.cos(theta),51000+1800*math.sin(theta),1200],"yaw_deg":a+90})
            for name, request in (("a",recipe),("explicit",{**base,"operations":normal}),("again",recipe)):
                data=cli("compose","base.json","-","--out",name+".pugc",obj=request)["data"]
                self.assertEqual(data["changes"],{"add":72,"update":0,"delete":0})
            pair=lambda name: [(work/(name+ext)).read_bytes() for ext in (".pugc",".pugc.json")]
            self.assertEqual(pair("a"),pair("explicit")); self.assertEqual(pair("a"),pair("again"))
            receipt=json.loads(pair("a")[1])
            ids=[row["id"] for row in receipt["instances"]]
            self.assertEqual(ids,[f"arc-{i}/{p['id']}" for i in range(24) for p in PARTS])
            orig=read_game(work/"a.pugc")
            i=ids.index("arc-7/cap")
            edit={"op":"update","id":"arc-7/cap","fields":{"at_cm":[50000,51234,1777]}}
            cli("compose","base.json","-","--out","moved.pugc",obj={**base,"operations":[RING,edit]})
            moved=read_game(work/"moved.pugc")
            self.assertNotEqual(orig["objects"][i],moved["objects"][i])
            orig["objects"][i]["spawnTransform"]["translation"]={"x":50000,"y":51234,"z":1777}
            self.assertEqual(orig,moved)
            for ops in ([{**RING,"skip":[7]},edit], [RING,normal[0]], [{**RING,"ring":{**RING["ring"],"count":4000}}]):
                fail=cli("compose","base.json","-","--out","a.pugc",obj={**base,"operations":ops},code=1)
                self.assertTrue(fail["diagnostics"])
                self.assertEqual(pair("a"),pair("again"))
            line={"op":"repeat","id":"lane","assembly":"frame","lateral_cm":15,
                  "path":{"points_cm":[[50000,51000,999],[50500,51000,888],[50500,51400,777]],"step_cm":200}}
            axis=["repeat-route","-","--id","lane","--surface-z-cm",100,110,125,"--width-cm",90,
                  "--height-cm",180,"--max-step-cm",12,"--out","axis.json"]
            cli(*axis,obj={**base,"operations":[line]})
            axis_payload=json.loads((work/"axis.json").read_bytes())
            self.assertEqual(axis_payload["checks"][0]["points_cm"],[[50000,51000,100],[50500,51000,110],[50500,51400,125]])
            cli(*axis,obj={**base,"operations":[line]},code=1)
            self.assertEqual(json.loads((work/"axis.json").read_bytes()),axis_payload)
            try: import tiktoken
            except ImportError: pass
            else:
                count=lambda doc:len(tiktoken.get_encoding("o200k_base").encode(
                    json.dumps(doc,separators=(",",":"),ensure_ascii=False)))
                self.assertLessEqual(count(recipe),250)
                self.assertGreater(count({**base,"operations":normal}),count(recipe))
