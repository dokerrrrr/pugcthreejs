"""Benchmark internal scene capacity and the native placement quota separately (POSIX)."""
import argparse
from copy import deepcopy
import json
from math import ceil
import os
from pathlib import Path
from shutil import which
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from time import perf_counter


def cli(exe, cwd, *args):
    with TemporaryFile() as out, TemporaryFile() as err:
        start = perf_counter()
        p = subprocess.Popen([exe, "--json", *map(str, args)], cwd=cwd, stdout=out, stderr=err)
        _, status, usage = os.wait4(p.pid, 0)
        p.returncode = os.waitstatus_to_exitcode(status)
        elapsed = perf_counter() - start
        out.seek(0); err.seek(0)
        raw = out.read()
        try:
            reply = json.loads(raw)
        except Exception as exc:
            raise RuntimeError(f"{args[0]} produced no machine response: {err.read(400)!r}") from exc
        if reply["exit_code"] != p.returncode:
            raise RuntimeError("Process and response exit codes differ")
        peak = usage.ru_maxrss / 1024 if sys.platform == "darwin" else usage.ru_maxrss
        metrics = {"ms":round(elapsed*1000,2),"peak_kib":round(peak),"stdout_bytes":len(raw),"exit":p.returncode}
        return reply, metrics


def percentile(values, q):
    return sorted(values)[max(0, ceil(q*len(values))-1)]


def summary(samples):
    return {f"{key}_{label}":percentile([s[key] for s in samples],q)
            for key in ("ms","peak_kib") for label,q in (("p50",.50),("p95",.95))}


def benchmark(baseline, ir, repeats, sizes):
    from hashlib import sha256
    if not hasattr(os, "wait4"):
        raise ValueError("Use POSIX for independent per-child peak RSS, or explicitly record that metric unavailable.")
    if not 1 <= repeats <= 30 or any(n not in (1000,3000,10000) for n in sizes):
        raise ValueError("Use 1–30 repeats of the registered 1k, 3k, 10k conditions.")
    outputs=[]
    with TemporaryDirectory(prefix="pugc-scale-") as temp:
        work=Path(temp)
        def ok(exe,*args):
            reply,metrics=cli(exe,work,*args)
            if reply["exit_code"]: raise RuntimeError(str(reply["diagnostics"][:2]))
            return reply,metrics
        ok(baseline,"init","template.json","--name","Mechanical capacity")
        ok(baseline,"place","template.json","slot","12005","--at-cm","42000","42000","1200","--assembly","Scale")
        template=json.loads((work/"template.json").read_bytes())
        exemplar=template["instances"][0]
        for n in sizes:
            rows=[]
            for i in range(n):
                o=deepcopy(exemplar); o["id"]=f"slot-{i:05}"
                o["spawnTransform"]["translation"].update(x=42000+(i%100)*240,y=42000+(i//100)*240)
                rows.append(o)
            project=work/f"internal-{n}.json"
            project.write_text(json.dumps({**template,"instances":rows},separators=(",",":")),encoding="utf-8")
            cond={"placements":n,"internal_project_bytes":project.stat().st_size,"native_expected":n<=3000,
                  "internal_runs":[],"native_runs":[]}
            for j in range(repeats):
                if ir:
                    snapshot=work/f"{n}-{j}-ir.json"
                    _,metrics=ok(ir,"scene-ir","read",project,"--out",snapshot)
                    doc=json.loads(snapshot.read_bytes())
                    if len(doc["placements"])!=n: raise AssertionError("IR dropped a placement")
                    cond["internal_runs"].append({**metrics,"snapshot_bytes":snapshot.stat().st_size})
                output=work/f"{n}-{j}.pugc"
                reply,metrics=cli(baseline,work,"build",project,output)
                diag=reply.get("diagnostics",[])
                if n<=3000:
                    if metrics["exit"] or not output.is_file(): raise AssertionError(reply)
                    verified,vm=ok(baseline,"validate",output)
                    if not verified["data"].get("valid",False): raise AssertionError(verified)
                    cond["native_runs"].append({**metrics,"verify_ms":vm["ms"],"map_bytes":output.stat().st_size,
                                                "map_sha256":sha256(output.read_bytes()).hexdigest()})
                else:
                    note=" ".join(str(d.get("message","")) for d in diag)
                    if not metrics["exit"] or output.exists() or output.with_suffix(".pugc.json").exists() or "10000/3000" not in note:
                        raise AssertionError((metrics,note,reply["data"]))
                    cond["native_runs"].append({**metrics,"wrote_map":False,"reason":note})
            cond["internal_summary"]=summary(cond["internal_runs"]) if ir else None
            cond["native_summary"]=summary(cond["native_runs"])
            outputs.append(cond)
    return {"regime":"mechanical static instances, static prop weight 1; not an author or player task",
            "percentile":"nearest rank; small n p95 is often the maximum",
            "repeats":repeats,"model_cost":None,"human_evaluation":"not_run","pubg_client":"not_run","conditions":outputs}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline",required=True); p.add_argument("--ir")
    p.add_argument("--repeats",type=int,default=5); p.add_argument("--sizes",type=int,nargs="+",default=[1000,3000,10000])
    p.add_argument("--out",type=Path,required=True); a=p.parse_args()
    if a.out.exists(): p.error("choose a new report path")
    report=benchmark(which(a.baseline) or str(Path(a.baseline).resolve()), (which(a.ir) or str(Path(a.ir).resolve())) if a.ir else None,a.repeats,a.sizes)
    with a.out.open("x",encoding="utf-8") as f: json.dump(report,f,indent=2); f.write("\n")
    print(json.dumps([{"placements":r["placements"],"native_expected":r["native_expected"],"internal":r["internal_summary"],
                        "native":r["native_summary"]} for r in report["conditions"]]))
if __name__=="__main__": main()
