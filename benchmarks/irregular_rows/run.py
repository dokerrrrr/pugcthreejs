"""Measure two real lowerers and an unchanged public pugc CLI. Requires tiktoken 0.12."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
from shutil import which
import subprocess

from arms import (BadRow,COLS,ORIGINAL,ORIGINAL_SOURCE,PYTHON_SOURCE,TEACH,lower_python,lower_table,mini,rows,table_payload)

def digest(data):return sha256(data).hexdigest()

def hashes(pair):return [digest(x) for x in pair]

def same_pose(a,b):
    if a["objectId"]!=b["objectId"]:return False
    x,y=a["spawnTransform"],b["spawnTransform"]
    for field in ("translation","scale3D"):
        if any(abs(x[field][k]-y[field][k])>1e-7 for k in "xyz"):return False
    return abs(abs(sum(x["rotation"][k]*y["rotation"][k] for k in "xyzw"))-1)<1e-8

def experiment(exe, work, tokenizer):
    tokens=lambda s:len(tokenizer.encode_ordinary(s))
    orig=mini(ORIGINAL)
    scalar=[dict(op="add",id=i,fields=dict(assembly="Court",objectId=o,at_cm=p,yaw_deg=y)) for i,o,p,y in ORIGINAL]
    macro=[dict(op="add_rows",defaults={"assembly":"Court"},columns=COLS[:-1],rows=ORIGINAL)]
    exact={"explicit_add":tokens(mini(scalar)),"proposed":tokens(mini(macro)),"python":tokens(ORIGINAL_SOURCE.replace("ROWS",orig))}
    assert exact=={"explicit_add":473,"proposed":250,"python":254},exact
    report={"scope":"scripted text protocol, not model exposure or billing","billed_tokens":None,"seen_tokens":None,
            "tokenizer":"tiktoken 0.12.0 / o200k_base, UTF-8 compact no trailing newline","original":exact,"cases":[]}
    for n in (12,48):
        spot=work/str(n);spot.mkdir();source=rows(n);record={"n":n,"rows_sha256":digest(mini(source).encode()),"arms":{}}
        def cli(args,*,code=0,log=None):
            p=subprocess.run([exe,"--json",*args],cwd=spot,capture_output=True,text=True,timeout=45)
            reply=json.loads(p.stdout)
            if p.returncode!=code or reply["exit_code"]!=code:raise RuntimeError((args[0],p.returncode,p.stdout[:350]))
            if log is not None:
                log.append({"args":args,"exit":p.returncode,"stdout_tokens":tokens(p.stdout),
                            "stderr_tokens":tokens(p.stderr),"output_bytes":len((p.stdout+p.stderr).encode())})
            return reply
        rev=cli(["init","base.json","--name","Двор"])["data"]["project_sha256"]
        base_bytes=(spot/"base.json").read_bytes()
        def write(name,content):(spot/name).write_text(mini(content),encoding="utf-8")
        def pair(name):return ((spot/(name+".pugc")).read_bytes(),(spot/(name+".pugc.json")).read_bytes())
        def save_pair(folder,stem,b):
            (folder/(stem+".pugc")).write_bytes(b[0]);(folder/(stem+".pugc.json")).write_bytes(b[1])
        def native_request(ops):return {"schema":1,"base_sha256":rev,"operations":ops}
        firsts,fixes,projects=[],[],[]
        for label,send,lower in (("table",table_payload,lower_table),("python",mini,lower_python)):
            arm_dir=spot/label;arm_dir.mkdir();log=[]
            payload=send(source); ops=lower(payload)
            write("request.json",native_request(ops))
            cli(["compose","base.json","request.json","--out","map.pugc"],log=log)
            checked=cli(["validate","map.pugc","--receipt","map.pugc.json"],log=log)
            assert checked["data"]["valid"]
            first=pair("map");firsts.append(first);save_pair(arm_dir,"original",first)
            bad=deepcopy(source);bad[n//2][4]=[1,1]
            try:lower(send(bad))
            except BadRow as exc:diag=exc.diagnostic
            else:raise AssertionError("Bad scale accepted")
            assert diag=={"row":n//2,"column":"scale","code":"three_finite_numbers"}
            # Secondary native negative control even if the prepared validator already caught it.
            raw=deepcopy(ops);raw[n//2]["fields"]["scale"]=[1,1];write("bad.json",native_request(raw))
            result=cli(["compose","base.json","bad.json","--out","map.pugc"],code=1)
            native_diag=result["diagnostics"][0]
            assert native_diag["instance_id"]==source[n//2][0] and "scale" in native_diag["field"]
            assert pair("map")==first
            # Re-present the corrected row. Build original again through each real lowerer.
            bad[n//2]=source[n//2]; restored=lower(send(bad)); assert restored==ops
            write("request.json",native_request(restored))
            cli(["compose","base.json","request.json","--out","map.pugc"],log=log)
            assert pair("map")==first
            imported=cli(["import","map.pugc","edited.json"],log=log)
            original_project=json.loads((spot/"edited.json").read_bytes());projects.append(original_project)
            patch={"schema":1,"base_sha256":imported["data"]["project_sha256"],
                   "operations":[{"op":"update","id":"p7","fields":{"scale":[1,1,1]}}]}
            write("update.json",patch)
            cli(["compose","edited.json","update.json","--out","fixed.pugc"],log=log)
            assert cli(["validate","fixed.pugc","--receipt","fixed.pugc.json"],log=log)["data"]["valid"]
            fixed=pair("fixed");fixes.append(fixed);save_pair(arm_dir,"fixed",fixed);assert fixed!=first
            cli(["import","fixed.pugc","readback.json"],log=log)
            changed=json.loads((spot/"readback.json").read_bytes())
            differences=[(a,b) for a,b in zip(original_project["instances"],changed["instances"],strict=True) if a!=b]
            assert len(differences)==1 and differences[0][0]["id"]=="p7"
            expected=deepcopy(differences[0][0]);expected["spawnTransform"]["scale3D"]={k:1 for k in "xyz"}
            if "game_original" in expected:
                # Import stores both editable transform and an immutable copy of the just-read native record.
                expected["game_original"]["spawnTransform"]["scale3D"]={k:1 for k in "xyz"}
            assert expected==differences[0][1]
            # Edition by row delta; intermediary expanded files are produced locally, not retyped by an author.
            broken=deepcopy(source[n//2]);broken[4]=[1,1]
            fields={"input":tokens(payload),"malformed_row":tokens(mini(broken)),"diagnostic":tokens(mini(diag)),
                    "corrected_row":tokens(mini(source[n//2])),"single_update":tokens(mini(patch)),
                    "native_cli_output":sum(l["stdout_tokens"]+l["stderr_tokens"] for l in log)}
            warm=sum(fields.values());cold=warm+tokens(TEACH[label])
            record["arms"][label]={"original_pair":hashes(first),"updated_pair":hashes(fixed),"corrected_id":"p7",
                    "bad_row":diag,"native_negative":{k:native_diag.get(k) for k in ("code","field","instance_id","message")},
                    "old_pair_preserved":True,"scripted_text_tokens":fields,"teaching_text":TEACH[label],
                    "teaching_cold_tokens":tokens(TEACH[label]),"total_warm":warm,"total_cold":cold,"cli":log}
        assert firsts[0]==firsts[1] and fixes[0]==fixes[1] and projects[0]["instances"]==projects[1]["instances"]
        # A real assembly control: same numeric native transforms, ineligible because derived IDs differ.
        defs={};copy_ops=[]
        for i,oid,at,yaw,scale in source:
            name="shape-"+str(len(defs));defs[name]=[{"id":"part","fields":{"objectId":oid,"at_cm":[0,0,0],"scale":scale}}]
            copy_ops.append({"op":"place_assembly","id":i,"assembly":name,"at_cm":at,"yaw_deg":yaw})
        req={**native_request(copy_ops),"assemblies":defs};write("assembly.json",req)
        cli(["compose","base.json","assembly.json","--out","assembly.pugc"])
        assert cli(["validate","assembly.pugc","--receipt","assembly.pugc.json"])["data"]["valid"]
        cli(["import","assembly.pugc","assembly-readback.json"])
        actual=json.loads((spot/"assembly-readback.json").read_bytes())["instances"];target=projects[0]["instances"]
        assert all(same_pose(a,b) for a,b in zip(actual,target,strict=True))
        assert [r["id"] for r in actual]==[r["id"]+"/part" for r in target]
        # Common generator and macro fields can also collide with a native array; old published pair stays intact.
        collision=deepcopy(source);collision[0][0]="nested-0";saved=pair("map")
        collision_ops=[{"op":"array","id":"nested","fields":{"objectId":12005,"assembly":"Двор","at_cm":[0,0,0]},
                        "axes":[{"count":1,"step_cm":[100,0,0]}]},*lower_table(table_payload(collision))]
        write("collision.json",native_request(collision_ops))
        cdiag=cli(["compose","base.json","collision.json","--out","map.pugc"],code=1)["diagnostics"][0]
        assert pair("map")==saved and cdiag["instance_id"]=="nested-0" and (spot/"base.json").read_bytes()==base_bytes
        arm=record["arms"];standalone=tokens(PYTHON_SOURCE.replace("ROWS",mini(source)))
        record.update({"base_sha256":rev,"initial_pairs_equal":True,"updated_pairs_equal":True,"native_array_conflict":cdiag["instance_id"],
            "place_assembly":{"verified_native_poses":len(actual),"different_ids":len(actual),"example":[target[7]["id"],actual[7]["id"]],
                              "input_tokens":tokens(mini(req))},
            "standalone_python_literal_tokens":standalone,"proposed_table_literal_tokens":tokens(table_payload(source)),
            "gain_percent_vs_prepared_python":{regime:round(100*(1-arm["table"]["total_"+regime]/arm["python"]["total_"+regime]),3)
                                               for regime in ("cold","warm")}})
        report["cases"].append(record)
    report["threshold_15_both"]=all(c["gain_percent_vs_prepared_python"][r]>=15 for c in report["cases"] for r in ("cold","warm"))
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--pugc",required=True)
    p.add_argument("--work",type=Path,required=True,help="New directory; existing data is never replaced")
    a=p.parse_args()
    import tiktoken
    if tiktoken.__version__!="0.12.0":p.error("Install tiktoken==0.12.0 for registered counts.")
    work=a.work.resolve()
    if work.exists():p.error("Choose a new work directory; no existing directory will be removed.")
    work.mkdir()
    doc=experiment(which(a.pugc) or str(Path(a.pugc).resolve()),work,tiktoken.get_encoding("o200k_base"))
    (work/"report.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps([{"n":c["n"],"gains":c["gain_percent_vs_prepared_python"]} for c in doc["cases"]]))
if __name__=="__main__":main()
