"""Frozen two-brief crossover of strong ordinary Python vs the repeat primitive."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import textwrap

HERE=Path(__file__).resolve().parent
ASSIGN={"A":[("main","cove"),("repeat","lane")],"B":[("repeat","cove"),("main","lane")],
        "C":[("main","lane"),("repeat","cove")],"D":[("repeat","lane"),("main","cove")]}
CONDITIONS={
    "cove": {"prefix":"cove","ring":{"center_cm":[52000,50900,1120],"radius_cm":1380,"count":11,
             "start_deg":-20,"sweep_deg":220},"yaw_deg":13,"skip":[3],"keys":[[0,0],[5,85],[10,0]],"exception":[7,19]},
    "lane": {"prefix":"lane","path":{"points_cm":[[50300,51000,1000],[51500,51000,1060],[51500,51960,1110]],
             "step_cm":240},"lateral_cm":70,"yaw_deg":-12,"skip":[6],"keys":[[0,15],[4,105],[9,15]],"exception":[2,-23]}}
PARTS=[{"id":"left","fields":{"objectId":12005,"at_cm":[-120,0,0]}},
       {"id":"right","fields":{"objectId":12005,"at_cm":[120,0,0]}},
       {"id":"shade","fields":{"objectId":12005,"at_cm":[0,0,260],"scale":[3,1,.5]}}]

def canonical(obj):return json.dumps(obj,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()

def brief(label):
    return {"brief":CONDITIONS[label],"parts":PARTS,
            "contract":"Make the map through the provided real pugc CLI, preserving the input base. Use one frame per original slot except skip; stable IDs prefix-i/left,right,shade and part order, assembly metadata prefix-i. Ring tangent facing in direction of travel (partial sweep includes ends). Path uses cumulative horizontal length, linearly interpolated pivot Z, outgoing tangent at corner and left offset. Add yaw offset once. Only shade gets vertically interpolated offsets (keys: [slot,cm]); exception [slot,delta_cm] adds once onto shade after the curve. Every object remains 12005 and retains scale. Write final output as output.pugc plus normal sidecar; run separate pugc validate. Strong stdlib helper is available to both arms. You're free to choose an approach and report a fallback. Do not inspect solutions, other sessions or label keys; no human or real client review is needed."}

def register():
    return {"family":"author a repeated static motif, then keep one hand-adjusted shade","schema":1,
            "arms":{"main":"unchanged main and reusable stdlib helper","repeat":"repeat CLI and same reusable stdlib helper"},
            "allocation":ASSIGN,"cases":{k:hashlib.sha256(canonical(brief(k))).hexdigest() for k in CONDITIONS},
            "common_helper_sha256":hashlib.sha256((HERE/"strong_repeat.py").read_bytes()).hexdigest(),
            "outcome":"all record IDs/order, translations, yaw (equivalent quaternions), scales, assembly grouping, original record preservation, and separate CLI validation",
            "blinding":"new independent author sessions; only own sequential runs visible; both tools labeled pugc; not a security boundary or blind to available capabilities; evaluator checks numeric criteria",
            "limitations":["one family", "no backend billed token telemetry", "prepared helper is provided to both arms and its size disclosed", "no human/client conclusions"]}

WRAPPER='''#!{python}
import json,subprocess,sys,time
from pathlib import Path
root=Path(__file__).resolve().parent
start=time.perf_counter()
inp=sys.stdin.buffer.read() if "-" in sys.argv[1:] else None
p=subprocess.run([{exe!r},*sys.argv[1:]],input=inp,capture_output=True)
with (root/"calls.jsonl").open("a") as f:
    safe=[Path(a).name if a.startswith("/") else a for a in sys.argv[1:]]
    f.write(json.dumps(dict(argv=safe,stdin_bytes=len(inp or b""),stdout_bytes=len(p.stdout),stderr_bytes=len(p.stderr),exit=p.returncode,ms=round((time.perf_counter()-start)*1000,2)))+"\\n")
sys.stdout.buffer.write(p.stdout);sys.stderr.buffer.write(p.stderr);raise SystemExit(p.returncode)
'''

def prepare(dst,baseline,candidate):
    import sys
    dst.mkdir()
    (dst/"registry.json").write_bytes(canonical(register())+b"\n")
    for author,schedule in ASSIGN.items():
        for i,(arm,name) in enumerate(schedule,1):
            w=dst/f"{author}{i}";w.mkdir()
            exe=str(Path(baseline if arm=="main" else candidate).resolve())
            for command in (["init","base.json","--name","Public garden"],["place","base.json","untouched","12005","--at-cm","49000","48500","1000","--assembly","Existing"]):
                subprocess.run([exe,"--json",*command],cwd=w,check=True,stdout=subprocess.DEVNULL)
            (w/"brief.json").write_text(json.dumps(brief(name),ensure_ascii=False,indent=2))
            shutil.copy2(HERE/"strong_repeat.py",w/"strong_repeat.py")
            (w/"pugc").write_text(WRAPPER.format(python=sys.executable,exe=exe));(w/"pugc").chmod(0o755)

def expected(c):
    import strong_repeat as s
    poses=list(s.ring(c["ring"]["center_cm"],c["ring"]["radius_cm"],c["ring"]["count"],
                      c["ring"]["start_deg"],c["ring"]["sweep_deg"]) if "ring" in c
               else s.path(c["path"]["points_cm"],c["path"]["step_cm"],c["lateral_cm"]))
    records=[]
    for i,(p,h) in enumerate(poses):
        if i in c["skip"]:continue
        for part in PARTS:
            key=part["id"];local=part["fields"]["at_cm"];rotation=math.radians(h+c["yaw_deg"])
            z=local[2]+(s.curve(i,c["keys"])+(c["exception"][1] if i==c["exception"][0] else 0) if key=="shade" else 0)
            pos=[p[0]+math.cos(rotation)*local[0],p[1]+math.sin(rotation)*local[0],p[2]+z]
            parent=f"{c['prefix']}-{i}";records.append((parent+"/"+key,parent,pos,
                       [0,0,math.sin(rotation/2),math.cos(rotation/2)],part["fields"].get("scale",[1,1,1])))
    return records

def judge(w,condition):
    from pugc_toolkit.pugc_codec import read_game
    receipt=json.loads((w/"output.pugc.json").read_bytes())
    native=read_game(w/"output.pugc")
    base=json.loads((w/"base.json").read_bytes())
    placements=receipt["instances"]
    assert receipt["pugc_sha256"]==hashlib.sha256((w/"output.pugc").read_bytes()).hexdigest()
    assert placements[0]["id"]=="untouched" and native["objects"][0]["spawnTransform"]==base["instances"][0]["spawnTransform"]
    e=expected(CONDITIONS[condition]); assert len(e)+1==len(placements)==len(native["objects"])
    for rec,row,(key,parent,pos,quat,scale) in zip(native["objects"][1:],placements[1:],e,strict=True):
        assert row["id"]==key and row["assembly"]==parent and rec["objectId"]==12005
        tr=rec["spawnTransform"]
        assert all(abs(tr["translation"][k]-v)<1e-6 for k,v in zip("xyz",pos))
        assert all(abs(tr["scale3D"][k]-v)<1e-7 for k,v in zip("xyz",scale))
        assert abs(abs(sum(tr["rotation"][k]*v for k,v in zip("xyzw",quat)))-1)<1e-8
    calls=[json.loads(s) for s in (w/"calls.jsonl").read_text().splitlines()]
    assert any("validate" in l["argv"] and l["exit"]==0 for l in calls)
    return {"status":"pass","native_rows":len(placements),"calls":calls,"billed_tokens":None,
            "map_sha256":receipt["pugc_sha256"]}

def main():
    p=argparse.ArgumentParser();sp=p.add_subparsers(dest="cmd",required=True)
    sp.add_parser("register");a=sp.add_parser("prepare");a.add_argument("dst",type=Path);a.add_argument("baseline");a.add_argument("candidate")
    a=sp.add_parser("judge");a.add_argument("dst",type=Path);a.add_argument("run")
    a=p.parse_args()
    if a.cmd=="register":print(json.dumps(register(),indent=2))
    elif a.cmd=="prepare":prepare(a.dst,a.baseline,a.candidate)
    else:
        arm,case=ASSIGN[a.run[0]][int(a.run[1])-1];print(json.dumps(judge(a.dst/a.run,case),indent=2))
if __name__=="__main__":main()
