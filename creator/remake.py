"""Small map-maker front door. Runs the installed pugc CLI; never imports its implementation."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def save(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value, out, ensure_ascii=False, indent=2)
        out.write("\n")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(*args):
    exe = shutil.which("pugc")
    if not exe:
        raise ValueError("pugc not found. Activate the environment where the wheel was installed.")
    p = subprocess.run([exe, "--agent", *map(str, args)], text=True, encoding="utf-8",
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        result = json.loads(p.stdout)
    except ValueError:
        raise ValueError(p.stderr.strip() or p.stdout[:1200] or "No JSON from pugc.") from None
    if p.returncode or result.get("status") not in ("ok", "warning"):
        raise ValueError(json.dumps(result.get("diagnostics") or result, ensure_ascii=False))
    return result["data"]


def flags(state, folder, material=False):
    common = ["--origin-cm", *state["origin_cm"]]
    for key in ("unit_cm", "up", "yaw_deg"):
        if state[key] is not None:
            common += ["--"+key.replace("_","-"), state[key]]
    if state["mtl"]:
        common += ["--mtl", folder / state["mtl"]]
    if material:
        if state["bundle_root"]:
            common += ["--bundle-root", folder / state["bundle_root"]]
        if state["obj_color_space"]:
            common += ["--obj-color-space", state["obj_color_space"]]
        common += ["--expect-geometry-sha256", state["geometry_sha256"]]
    return common


def relative(path, folder):
    if path is None:
        return None
    try:
        return os.path.relpath(path.resolve(strict=True), folder)
    except ValueError:  # Different drives on Windows.
        return str(path.resolve(strict=True))


def start(a, w):
    src = a.source.resolve(strict=True)
    if src.suffix.lower() not in {".glb", ".gltf", ".obj"}:
        raise ValueError("This starter is for GLB, glTF and OBJ. Photos: pugc appearance board; other formats: pugc reference import --help.")
    if src.suffix.lower() == ".obj" and (a.unit_cm is None or a.up is None):
        raise ValueError("OBJ needs real source units and axes: supply --unit-cm and --up (not guessed).")
    state = {k: getattr(a,k) for k in ("origin_cm","unit_cm","up","yaw_deg","obj_color_space")}
    state.update({k: relative(getattr(a,k),w) for k in ("source","mtl","bundle_root")})
    w.mkdir(parents=True, exist_ok=False)
    # Write session last: interrupted staging is not a usable session and never overwrites another.
    g = run("reference","import",src,*flags(state,w),"--out",w/"geometry.json")
    state["geometry_sha256"] = g["geometry_sha256"]
    m = run("appearance","inspect",src,*flags(state,w,True),"--limit",3,"--out",w/"materials.json")
    state["appearance_sha256"] = m["appearance_sha256"]
    b = run("init",w/"base.json","--name",a.name,"--manual-reference")
    save(w/"recipe.json",{"schema":1,"base_sha256":b["project_sha256"],"operations":[],"checks":[]})
    rows = [{k:p[k] for k in ("id","name","material","bounds_cm","obb")} for p in load(w/"geometry.json")["parts"]]
    save(w/"parts.json",rows)
    save(w/"session.json",state)
    return dict(stage="reference_ready_not_a_map",parts=len(rows),coverage=m["coverage"],bounds_cm=g["bounds_cm"],
                files=["parts.json","materials.json","base.json","recipe.json"],next="This is an empty measurement session. Open textured source views with visual-start; author each placement yourself.")


def evidence(s,w):
    src = w/s["source"]
    opts = flags(s,w,True)
    m = run("appearance","inspect",src,*opts,"--limit",1)
    if m["appearance_sha256"] != s["appearance_sha256"]:
        raise ValueError("Source finish changed. Start a new session; do not compare against stale evidence.")
    return src,opts


def check(a,w,s):
    p = a.map.resolve(strict=True)
    pair = run("release-status",p)
    if pair.get("state") != "observed" or not pair.get("pair_sha256"):
        raise ValueError("Expected a complete saved .pugc and its adjacent .pugc.json.")
    src, opts = evidence(s,w)
    out = a.out.resolve()
    cameras = a.cameras.resolve(strict=True) if a.cameras else None
    if a.island and not a.preview:
        raise ValueError("--island requires --preview: the island is not part of an albedo score.")
    declared = load(cameras) if cameras else None
    resolution = declared.get("resolution") if isinstance(declared, dict) else None
    if resolution is not None and (not isinstance(resolution,list) or len(resolution)!=2
                                   or any(type(x) is not int or x<32 or x>1600 for x in resolution)):
        raise ValueError("Invalid resolution in the camera file.")
    if a.size and resolution and list(a.size)!=resolution:
        raise ValueError(f"Frozen cameras require --size {resolution[0]} {resolution[1]}; omit --size to use it automatically.")
    size = a.size or resolution or (480,360)
    common = [src,p,*opts,"--expect-pair-sha256",pair["pair_sha256"],"--size",*size]
    if cameras:
        common += ["--cameras",cameras]
    out.mkdir(parents=True,exist_ok=False)
    r = run("appearance","compare",*common,"--out",out/"compare")
    save(out/"comparison-summary.json",r)
    if a.preview:
        view = common.copy()
        if a.chromium:
            view += ["--chromium",a.chromium]
        if a.island:
            view += ["--base-level",a.island.resolve(strict=True)]
        run("appearance","preview",*view,"--out",out/"preview")
    result = dict(stage="measured_not_accepted",pair_sha256=pair["pair_sha256"],comparison="comparison-summary.json",
                  preview="preview/" if a.preview else None,client_status="unverified",
                  next="Inspect coverage and local errors, check passages independently; do not call this a PUBG client test.")
    save(out/"check.json",result)
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in {"visual-start","visual-init","visual-pick","visual-edit","visual-cost","visual-brush","visual-swatch","visual-match","visual-audition","visual-review","visual-preflight"}:
        return subprocess.call([sys.executable, "-m", "pugc_toolkit", "--agent", "reference", *argv])
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    st=sub.add_parser("start",help="Measure an external source and create an empty native recipe.")
    st.add_argument("source",type=Path)
    st.add_argument("work",type=Path,help="A NEW directory; existing paths are never replaced.")
    st.add_argument("--origin-cm",nargs=3,type=float,required=True,metavar=("X","Y","Z"))
    st.add_argument("--name",default="Remake")
    st.add_argument("--unit-cm",type=float)
    st.add_argument("--up",choices=["X","Y","Z"])
    st.add_argument("--yaw-deg",type=float)
    st.add_argument("--mtl",type=Path)
    st.add_argument("--bundle-root",type=Path)
    st.add_argument("--obj-color-space",choices=["linear","srgb"])
    rank=sub.add_parser("rank",help="Compare measured native candidates for a role; no automatic placement.")
    rank.add_argument("work",type=Path); rank.add_argument("part")
    rank.add_argument("--ids",type=int,nargs="+"); rank.add_argument("--limit",type=int,default=4)
    ck=sub.add_parser("check",help="Measure a SAVED native pair and optionally render actual matched views.")
    ck.add_argument("work",type=Path); ck.add_argument("map",type=Path)
    ck.add_argument("--out",type=Path,required=True)
    ck.add_argument("--cameras",type=Path); ck.add_argument("--size",nargs=2,type=int,help="Defaults to the frozen camera file resolution, otherwise 480 360.")
    ck.add_argument("--preview",action="store_true"); ck.add_argument("--chromium")
    ck.add_argument("--island",type=Path)
    a=parser.parse_args(argv)
    try:
        w=a.work.resolve()
        if a.action=="start":
            result=start(a,w)
        else:
            s=load(w/"session.json")
            if a.action=="rank":
                src,opts=evidence(s,w)
                ids=["--ids",*a.ids] if a.ids else []
                result=run("appearance","rank",src,*opts,"--part",a.part,*ids,"--limit",a.limit)
                if result.get("status")=="unavailable" and not result.get("candidates"):
                    # Never turn an unknown surface into a measured colour match.
                    fallback=run("reference","fit",w/"geometry.json","--part",a.part,*ids,
                                 "--limit",min(3,a.limit))
                    result["geometry_only_alternative"]={
                        "appearance":"not_matched","status":fallback.get("status"),
                        "candidates":[{k:v for k,v in row.items() if k in (
                            "objectId","name","confidence","recommendation","worst_projection_iou")}
                            for row in fallback.get("candidates",[])],
                        "next":"Manual geometric options only. Review native visible faces with appearance finishes/preview; split the part if none is suitable."}
            else:
                result=check(a,w,s)
        print(json.dumps(result,ensure_ascii=False))
        return 0
    except (OSError,ValueError,KeyError) as e:
        print(str(e),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
