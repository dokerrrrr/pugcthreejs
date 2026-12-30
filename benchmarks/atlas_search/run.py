"""Replay the frozen atlas corpus: pinned CLI vs weight-free deterministic candidate."""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from math import ceil, isfinite, comb
import os
from pathlib import Path
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORPUS = HERE / "cases.json"
FIXTURES = HERE / "fixtures.sha256.json"
BASIS = {
    "+z": (1, 2, 3), "-z": (1, -2, -3), "-y": (1, 3, -2),
    "+y": (-1, 3, 2), "+x": (2, 3, 1), "-x": (-2, 3, -1),
}
BLIND_FIELDS = {"name", "english", "identity", "category", "recognizable",
                "finish_hints", "building_access", "material"}
PROHIBITED_FIELDS = {"operations", "instances", "spawnTransform"}
FLOAT_SLOP = 0.00051


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def dumps(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n"


def verify_corpus():
    manifest = json.loads(FIXTURES.read_bytes())
    data = json.loads(CORPUS.read_bytes())
    cases = data["cases"]
    if set(manifest) != {"cases.json", *(c["image"] for c in cases if "image" in c)}:
        raise ValueError("Fixture manifest and case list diverge.")
    if data["schema"] != 1 or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Invalid benchmark case list.")
    for k, v in manifest.items():
        path = (HERE / k).resolve()
        if not path.is_relative_to(HERE) or sha(path) != v:
            raise ValueError(f"Fixture {k} is missing or has changed.")
    for c in cases:
        if c.get("request", {}).get("ids") and not set(c["accept"]) <= set(c["request"]["ids"]):
            raise ValueError(f"Invalid whitelist label: {c['id']}")
        if c["track"] == "negative" and c["accept"]:
            raise ValueError(f"Negative case has positive labels: {c['id']}")
        if c["track"] != "negative" and not c["accept"]:
            raise ValueError(f"Missing positive labels: {c['id']}")
        if c.get("accept_sides") and set(map(int, c["accept_sides"])) != set(c["accept"]):
            raise ValueError(f"Invalid sided labels: {c['id']}")
    return data, manifest


def expand(data):
    for case in data["cases"]:
        for lang, query in case.get("prompts", {"image": ""}).items():
            req = {**case["request"], "limit": 5}
            if query:
                req["query"] = query
            yield {**case, "key": f"{case['id']}/{lang}", "language": lang, "request": req}


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def check_baseline(repo, sha_full):
    if git(repo, "rev-parse", "HEAD") != sha_full or git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Baseline must be a clean checkout of the exact pinned commit.")


def read_catalog(repo):
    directory = repo / "catalog"
    meta = json.loads((directory / "placement_profile.json").read_bytes())
    measurements = json.loads(gzip.decompress((directory / "atlas/measurements.json.gz").read_bytes()))
    family, group = {}, set()
    for line in (directory / "prop_labels.txt").read_text(encoding="utf8").splitlines():
        if not line or line.startswith("#"):
            continue
        ranges, en, _, forms, _, _ = line.split("|")
        for part in ranges.split(","):
            ends = list(map(int, part.split("-")))
            for i in range(ends[0], ends[-1]+1):
                family[i] = en.strip()
                if "cluster" in forms.split():
                    group.add(i)
    return meta, measurements, family, group


def pugc(repo, args, executable=None, cwd=None):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if executable:
        env.pop("PYTHONPATH",None)
        cmd=[str(executable.resolve()),"--json",*args]
    else:
        env["PYTHONPATH"]=str(repo)
        cmd=[sys.executable,"-m","pugc_toolkit","--json",*args]
    start = time.perf_counter()
    r = subprocess.run(cmd, cwd=cwd or repo, env=env,
                       capture_output=True, text=True, timeout=120)
    elapsed = (time.perf_counter() - start) * 1000
    try:
        parsed = json.loads(r.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Pinned CLI returned no envelope (status {r.returncode}): {r.stderr[-600:]}") from exc
    if r.returncode != 0 and not parsed.get("diagnostics"):
        raise RuntimeError(f"Pinned CLI failed without a diagnostic: {r.stderr[-600:]}")
    return parsed, elapsed, r.returncode


def project_fixture(repo, directory, profile):
    p = directory / "near_full.json"
    data, _, code = pugc(repo, ["init", str(p), "--name", "Atlas #79 fixed budget check"])
    if code:
        raise RuntimeError(f"Could not initialize budget fixture: {data}")
    j = json.loads(p.read_bytes())
    # init writes the wall clock into editFileData; pin the harmless metadata
    # so we can require the actual input project bytes to match across runs.
    j["game"]["editFileData"].update(createTime=1700000000,lastModifiedTime=1700000000)
    # Pure test data, this does not edit the person's map or publish a .pugc.
    j["instances"] = [
        {"id": f"fixed-{i:04}", "objectId": 16200, "assembly": "fixture", "zone": "near",
         "game_transform": {"translation": {"x": (i % 55)*200, "y": (i // 55)*200, "z": 0},
                            "rotation": {"x": 0, "y": 0, "z": 0, "w": 1},
                            "scale3D": {"x": 1, "y": 1, "z": 1}}}
        for i in range(2999)
    ]
    # Write key names for the pinned native schema, not a guessed layout.
    env = {**os.environ, "PYTHONPATH": str(repo), "PYTHONDONTWRITEBYTECODE": "1"}
    fixed = subprocess.check_output(
        [sys.executable, "-c", "import json; from pugc_toolkit.game_space import TRANSFORM, transform_cm; "
         "print(json.dumps((TRANSFORM,transform_cm([0,0,0]))))"],
        cwd=repo, env=env, text=True)
    transform, example = json.loads(fixed)
    for k, item in enumerate(j["instances"]):
        item.pop("game_transform")
        # Keep all authored data synthetic and apply canonical coordinate keys.
        item[transform] = {**example}
        for name, value in example.items():
            if isinstance(value, dict) and set("xyzw") != value.keys() and name.lower().startswith(("translation","position","location")):
                item[transform][name] = {**value, "x": (k % 55)*200, "y": (k // 55)*200}
    p.write_text(dumps(j), encoding="utf8")
    parsed, _, status = pugc(repo, ["inspect", str(p)])
    if status:
        raise RuntimeError(f"Invalid budget fixture: {parsed}")
    counts = parsed["data"]["budget"] if "budget" in parsed["data"] else []
    if isinstance(counts, dict):
        counts = counts.get("rows", [])
    if counts and next(x["remaining"] for x in counts if x["key"] == "prop") != 1:
        raise ValueError("Fixed project must have one prop unit remaining.")
    if profile["objects"]["16200"]["weight"] != 1:
        raise ValueError("The fixed budget item must cost one unit.")
    return p


def command_for(case, project):
    req = case["request"]
    args = ["atlas", "find"]
    if req.get("query"):
        args.append(req["query"])
    for key, val in req.items():
        if key == "query":
            continue
        flag = "--" + key.replace("_", "-")
        if isinstance(val, bool):
            if val:
                args.append(flag)
        elif isinstance(val, list):
            args.extend([flag, *map(str, val)])
        else:
            args.append(f"{flag}={val}")
    if case.get("image"):
        args.extend(["--image", str(HERE / case["image"])])
    if case.get("project"):
        args.extend(["--project", str(project)])
    return args


def keys_below(value, keys):
    if isinstance(value, dict):
        return (set(value) & keys) | set().union(*(keys_below(v, keys) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(keys_below(v, keys) for v in value))
    return set()


def limits_for(profile, oid):
    meta = profile["objects"][str(oid)]
    for rule in profile["rules"]:
        if rule.get("match") == "all" or all(
            k not in rule or rule[k] == val
            for k, val in (("objectType", meta["type"]), ("subCategory", meta["category"]), ("objectId", oid))
        ):
            yield rule


def native_size(row):
    return [high - low for low, high in zip(*row["bounds_cm"])]


@lru_cache(maxsize=4800)
def decoded_mask(data):
    s = base64.b64decode(data, validate=True)
    if len(s) != 48*48:
        raise ValueError("Invalid depth mask")
    return s


def opens(mask, width, height, wanted):
    # Independent check of the requested centred box and opposite occupied
    # rays, not the fit's reported dimensions or the production void routine.
    if width <= 0 or height <= 0:
        return False
    nx, ny = (ceil(wanted[0]*24/width - 1e-12), ceil(wanted[1]*24/height - 1e-12))
    if max(nx, ny) >= 24:
        return False
    z = decoded_mask(mask)
    l, r, t, b = 24-nx, 24+nx, 24-ny, 24+ny
    if any(any(z[y*48+l:y*48+r]) for y in range(t,b)):
        return False
    return all((any(z[24*48:24*48+l]), any(z[24*48+r:25*48]),
                any(z[24:t*48:48]), any(z[b*48+24::48])))


def violations(case, hit, profile, measurements, group):
    q, oid, fit = case["request"], hit["objectId"], hit["fit"]
    ref = measurements["rows"][str(oid)]
    meta = profile["objects"][str(oid)]
    bad = []
    if q.get("ids") is not None and oid not in q["ids"]:
        bad.append("whitelist")
    if q.get("side") and q["side"] != hit["side"]:
        bad.append("signed_face")
    if q.get("single") and oid in group:
        bad.append("group")
    if q.get("exclude_destructible") and meta["category"] == "Destructible":
        bad.append("destructible")
    if "max_weight" in q and meta["weight"] > q["max_weight"]:
        bad.append("weight")
    if case.get("project") == "near_full":
        copied_cost = q.get("copies", 1)*meta["weight"]
        occupied = {r["key"] for r in limits_for(profile, 16200)}
        if any(r.get("limit") is not None and (2999 if r["key"] in occupied else 0) + copied_cost > r["limit"]
               for r in limits_for(profile, oid)):
            bad.append("budget")
    lo, hi = q.get("scale_range", [profile["scale_min"], float("inf")])
    s = fit["scale"]
    if any(not isfinite(v) or not lo <= v <= hi or
           round(v, profile["scale_decimal_places"]) != v for v in s):
        bad.append("scale_range")
    if q.get("uniform") and len(set(s)) != 1:
        bad.append("uniform")
    # Only the benchmark's explicit enterable house needs lock certification;
    # no shared name/category heuristic is used as an audit oracle.
    if oid == 10049 and not q.get("allow_building_scale") and s != [1, 1, 1]:
        bad.append("enterable_scale")
    if case.get("require_stretch_warning") and (max(s)/min(s) < 4 or "nonuniform_stretch" not in hit["warnings"]):
        bad.append("stretch_warning")
    measured = [v*k for v,k in zip(native_size(ref), s)]
    side = hit["side"]
    if q.get("face_cm"):
        patch = ref["faces"][side].get("patch")
        if not patch:
            return bad + ["patch_absent"]
        w, h, depth = [measured[abs(i)-1] for i in BASIS[side]]
        l,t,r,b = patch["rect48"]
        wh = [w*(r-l)/48, h*(b-t)/48]
        if fit["turn_deg"] == 90:
            wh.reverse()
        tolerance = q.get("tolerance_cm")
        if tolerance is not None and any(abs(a-b)>tolerance+FLOAT_SLOP for a,b in zip(wh, q["face_cm"])):
            bad.append("patch_dimensions")
        if "max_depth_cm" in q and depth > q["max_depth_cm"] + FLOAT_SLOP:
            bad.append("whole_depth")
        if any(abs(a-b)>FLOAT_SLOP for a,b in zip(wh, fit["patch_size_cm"])):
            bad.append("patch_receipt")
    else:
        computed = [measured[abs(i)-1] for i in fit.get("axes", (1,2,3))]
        if any(abs(a-b)>FLOAT_SLOP for a,b in zip(computed, fit["size_cm"])):
            bad.append("dimensions_receipt")
        if "size_cm" in q and "tolerance_cm" in q and any(
            abs(a-b)>q["tolerance_cm"]+FLOAT_SLOP for a,b in zip(computed,q["size_cm"])
        ):
            bad.append("whole_dimensions")
        if "min_opening_cm" in q:
            w,h,_ = [measured[abs(i)-1] for i in BASIS[side]]
            if not opens(ref["faces"][side]["depth48"],w,h,q["min_opening_cm"]):
                bad.append("sampled_opening")
    return bad


def evaluate(case, result, elapsed, diagnostic, profile, measurements, family, group):
    rows = result.get("results", [])
    accepted = []
    findings = []
    for order, hit in enumerate(rows, 1):
        oid = hit["objectId"]
        side_ok = hit["side"] in case.get("accept_sides", {}).get(str(oid), [hit["side"]])
        valid = oid in case["accept"] and side_ok
        if valid:
            accepted.append(order)
        problems = violations(case, hit, profile, measurements, group)
        fields = {k: hit["fit"][k] for k in ("scale","axes","face_axes","size_cm",
                                                "patch_size_cm","normal_depth_cm","center_void_cm") if k in hit["fit"]}
        row = {"objectId": oid, "side": hit["side"], "match": hit["match"], "warnings": hit["warnings"],
               "fit": fields, "violations": problems, "accepted": valid}
        if "local_similarity" in hit:
            row["similarity"] = hit["local_similarity"]
        findings.append(row)
    leaks = keys_below(rows, BLIND_FIELDS) if case["request"].get("blind") else set()
    placement_fields = keys_below(result, PROHIBITED_FIELDS)
    return {
        "key": case["key"], "scenario": case["id"], "track": case["track"], "split": case["split"],
        "language": case["language"], "source": case.get("source"),
        "whitelist": "ids" in case["request"], "positive": bool(case["accept"]),
        "request_status": "diagnostic" if diagnostic else result.get("status","invalid_envelope"),
        "diagnostic": diagnostic, "latency_ms": round(elapsed,3), "rows": findings,
        "first_acceptable_rank": min(accepted) if accepted else None,
        "distinct_families": len({family.get(r["objectId"],str(r["objectId"])) for r in rows}),
        "acceptable_families": len({family.get(r["objectId"],str(r["objectId"]))
                                    for r, short in zip(rows, findings) if short["accepted"]}),
        "blind_leaks": sorted(leaks), "placement_fields": sorted(placement_fields),
    }


def rate(a,b):
    return {"hits":a,"n":b,"rate":round(a/b,4) if b else None}


def millis(vals):
    vals=sorted(vals)
    return {"n":len(vals),"median_ms":round(statistics.median(vals),2),
            "p95_ms":round(vals[ceil(.95*len(vals))-1],2)} if vals else {"n":0}


def metrics(rows):
    p = [r for r in rows if r["positive"]]
    neg = [r for r in rows if not r["positive"]]
    rec = [item for r in rows for item in r["rows"]]
    return {
        "queries": len(rows), "top1": rate(sum(r["first_acceptable_rank"] == 1 for r in p),len(p)),
        "top5": rate(sum(r["first_acceptable_rank"] is not None for r in p),len(p)),
        "negative_false_positives": rate(sum(bool(r["rows"]) for r in neg),len(neg)),
        "violating_results": rate(sum(bool(r["violations"]) for r in rec),len(rec)),
        "diagnostics": sum(r["diagnostic"] is not None for r in rows),
        "blind_leaks": sum(bool(r["blind_leaks"]) for r in rows),
        "placement_fields": sum(bool(r["placement_fields"]) for r in rows),
        "mean_families_top5": round(statistics.mean(r["distinct_families"] for r in p),3) if p else None,
        "mean_accepted_families_top5": round(statistics.mean(r["acceptable_families"] for r in p),3) if p else None,
        "returned_results": len(rec), "latency": millis([r["latency_ms"] for r in rows]),
    }


def summaries(rows):
    by = {"all": rows}
    for key in ("track","language","source"):
        for val in sorted({r[key] for r in rows if r[key]}):
            by[f"{key}:{val}"] = [r for r in rows if r[key]==val]
    by["real_photos_positive"]=[r for r in rows if r["source"]=="commons_photo" and r["positive"]]
    by["opaque_render_positive"]=[r for r in rows if r["source"]=="new_camera_opaque"]
    by["hard_negatives"]=[r for r in rows if r["track"]=="negative" and r["whitelist"]]
    by["open_negatives"]=[r for r in rows if r["track"]=="negative" and not r["whitelist"]]
    by["open_description_ru"]=[r for r in rows if r["track"]=="description" and r["language"]=="ru"]
    by["open_description_en"]=[r for r in rows if r["track"]=="description" and r["language"]=="en"]
    by["open_catalog_positives"]=[r for r in rows if r["positive"] and not r["whitelist"]]
    return {n:metrics(data) for n,data in by.items()}


def gate(baseline, candidate):
    """Predetermined decision guard. A pass is necessary, not sufficient for default activation."""
    first, second = baseline["summary"], candidate["summary"]
    b = {r["key"]:r for r in baseline["rows"]}
    c = {r["key"]:r for r in candidate["rows"]}
    if b.keys() != c.keys():
        raise ValueError("Reports do not cover the same fixed queries.")
    sacrificed = [key for key in b if b[key]["split"]=="control" and (
        b[key]["first_acceptable_rank"] == 1 and c[key]["first_acceptable_rank"] != 1 or
        b[key]["first_acceptable_rank"] is not None and c[key]["first_acceptable_rank"] is None)]
    rules = {
        "preserve_all_passing_controls": not sacrificed,
        "zero_hard_violations_and_negative_returns": second["all"]["violating_results"]["hits"] == 0 and
                  second["hard_negatives"]["negative_false_positives"]["hits"] == 0,
        "no_blind_names_or_placement_output": not (second["all"]["blind_leaks"] or
                                                     second["all"]["placement_fields"]),
        "no_new_open_negative_false_positives": all(
            not c[k]["rows"] or b[k]["rows"] for k in b if b[k]["track"]=="negative" and not b[k]["whitelist"]),
        "stronger_descriptions_in_both_languages": all(
            second[g]["top5"]["hits"] >= first[g]["top5"]["hits"]+2 and
            second[g]["top1"]["hits"] >= first[g]["top1"]["hits"]
            for g in ("open_description_ru","open_description_en")),
        "stronger_on_actual_photos": second["real_photos_positive"]["top5"]["hits"] >=
                                      first["real_photos_positive"]["top5"]["hits"]+2 and
                                      second["real_photos_positive"]["top1"]["hits"] >=
                                      first["real_photos_positive"]["top1"]["hits"],
        "no_reuse_or_patch_top5_regression": all(
            second[g]["top5"]["hits"] >= first[g]["top5"]["hits"] for g in ("track:reuse","track:patch")),
    }
    # Small fixture, related RU/EN queries and repeated assets: report paired
    # discordances at scenario level as diagnostic only, without claims about
    # representativeness or independence across all 86 queries.
    groups = sorted({r["scenario"] for r in b.values() if r["positive"]})
    wins, losses, ties = 0, 0, 0
    for group in groups:
        ks = [k for k in b if b[k]["scenario"]==group]
        before = sum(b[k]["first_acceptable_rank"] is not None for k in ks)
        after = sum(c[k]["first_acceptable_rank"] is not None for k in ks)
        wins += after > before
        losses += after < before
        ties += after == before
    n = wins + losses
    p = min(1, 2*sum(comb(n,j) for j in range(min(wins,losses)+1))/2**n) if n else 1
    return {"passes_fixed_gate": all(rules.values()), "checks": rules, "lost_control_cases": sacrificed,
            "descriptive_paired_scenario_top5": {"better":wins,"worse":losses,"tied":ties,
                                                 "two_sided_sign_test_p_descriptive_only":round(p,5)}}


def text_release_gate(baseline, production):
    checked=gate(baseline,production)
    rules={k:v for k,v in checked["checks"].items() if k!="stronger_on_actual_photos"}
    b={r["key"]:r for r in baseline["rows"]}
    p={r["key"]:r for r in production["rows"]}
    rules["no_existing_photo_hit_loss"] = all(
        p[k]["first_acceptable_rank"] is not None
        for k,r in b.items() if r["language"]=="image" and r["first_acceptable_rank"] is not None
    )
    rules["no_existing_photo_top1_regression"] = all(
        p[k]["first_acceptable_rank"]==1
        for k,r in b.items() if r["language"]=="image" and r["first_acceptable_rank"]==1
    )
    return {"passed":all(rules.values()),"checks":rules}

def timing_env(repo, manifest):
    from PIL import Image
    return {"python":platform.python_version(),"pillow":Image.__version__,"platform":platform.platform(),
            "fixture_sha256":dict(sorted(manifest.items())),
            "pinned_commit":git(repo,"rev-parse","HEAD"),
            "measurements_sha256":sha(repo/"catalog/atlas/measurements.json.gz"),
            "profile_sha256":sha(repo/"catalog/placement_profile.json"),
            "labels_sha256":sha(repo/"catalog/prop_labels.txt")}


def cli_replay(a, repo, cases, project, measured):
    def check(c):
        response, ms, status = pugc(repo,command_for(c,project),executable=a.pugc,cwd=project.parent)
        diag = (response.get("diagnostics") or [None])[0]
        if status and (not diag or diag.get("code") != "atlas_invalid"):
            raise RuntimeError(f"Unexpected pinned CLI failure for {c['key']}: {diag}")
        return evaluate(c, response.get("data") or {}, ms, diag, *measured)
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        return list(pool.map(check,cases))


def runtime_atlas(repo, executable, cwd):
    """Record the invoked package's atlas separately from the pinned audit truth."""
    info, _, status = pugc(repo,["atlas","info"],executable=executable,cwd=cwd)
    if status:
        raise RuntimeError("The selected runtime's atlas info could not be read.")
    evidence={"atlas_info":info["data"]}
    if executable is None:
        evidence.update(measurements_sha256=sha(repo/"catalog/atlas/measurements.json.gz"),
                        labels_sha256=sha(repo/"catalog/prop_labels.txt"))
    else:
        # For normal venv/install scripts, use the adjacent interpreter with
        # an isolated sys.path, never import the source checkout by accident.
        candidates=(executable.absolute().parent/"python",executable.absolute().parent/"python.exe")
        interpreter=next((p for p in candidates if p.is_file()),None)
        if interpreter:
            query=("import hashlib,json; from pugc_toolkit import __version__ as version; "
                   "from pugc_toolkit.prop_atlas import ATLAS,LABELS; "
                   "print(json.dumps({'version':version, "
                   "'measurements_sha256':hashlib.sha256((ATLAS/'measurements.json.gz').read_bytes()).hexdigest(),"
                   "'labels_sha256':hashlib.sha256(LABELS.read_bytes()).hexdigest()}))")
            env={k:v for k,v in os.environ.items() if k!="PYTHONPATH"}
            got=subprocess.run([str(interpreter),"-I","-c",query],cwd=cwd,env=env,
                               text=True,capture_output=True,timeout=30)
            if got.returncode==0:
                evidence.update(json.loads(got.stdout))
        if "measurements_sha256" not in evidence:
            evidence["raw_atlas_digest_status"]="Not independently located; atlas_info is from the invoked CLI."
    return evidence


def candidate_replay(a, cases, project, measured, overview):
    sys.path.insert(0,str(ROOT))
    from pugc_toolkit import atlas_retrieval, prop_atlas
    from photo_experiment import compare_photo
    from pugc_toolkit.inspect_project import read_project
    from pugc_toolkit.ugc_project import _game_records
    from pugc_toolkit.ugc_validation import budget_rows

    # Baseline is always the original pin. In the #79 worktree the candidate
    # uses identical stock; on the integrated branch it may use a material-only
    # bake, with the physical audit still tied to the same geometry/profile.
    data, candidate_profile = prop_atlas.index()
    if (candidate_profile != measured[0] or data["rows"].keys() != measured[1]["rows"].keys() or
        any(r["bounds_cm"] != measured[1]["rows"][k]["bounds_cm"] or
            any(f["depth48"] != measured[1]["rows"][k]["faces"][side]["depth48"]
                for side,f in r["faces"].items()) for k,r in data["rows"].items())):
        raise ValueError("Candidate geometry or budget differs from the immutable audit.")
    budget = budget_rows(_game_records(read_project(project)[0])["objects"],measured[0])
    result = []
    for case in cases:
        image_path = HERE / case["image"] if case.get("image") else None
        start = time.perf_counter()
        request=case["request"]
        limit=budget if case.get("project") else None
        if image_path:
            from pugc_toolkit.atlas_sheet import image_features
            features=image_features(image_path)
        else:
            features=None
        response=prop_atlas.find(request,baseline=limit,image_features=features)
        if image_path and not request.get("face_cm"):
            options,evidence=compare_photo(image_path,request,limit,atlas_retrieval.geometry_pool)
            if options:
                rows=prop_atlas._diverse(options,request["limit"])
                if request.get("blind"):
                    rows=[atlas_retrieval.blind(row) for row in rows]
                response={**response,"status":"matched","results":rows,"image_evidence":evidence}
        elif not image_path:
            response=atlas_retrieval.refine_description(request,response,budget=limit)
        result.append(evaluate(case,response,(time.perf_counter()-start)*1000,None,*measured))
        if len(result)%15==0:
            print(f"{len(result)}/{len(cases)}",file=sys.stderr,flush=True)
    overview["candidate"] = {
        "kind":"deterministic, no weights or extra runtime dependencies",
        "atlas_measurements_sha256":sha(prop_atlas.ATLAS/"measurements.json.gz"),
        "labels_sha256":sha(prop_atlas.LABELS),
        "implementation_sha256":{"atlas_retrieval.py":sha(ROOT/"pugc_toolkit/atlas_retrieval.py"),
                                  "photo_experiment.py":sha(HERE/"photo_experiment.py")},
        "peak_process_rss_kib_linux":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "timing":"one Python process; in-memory stock descriptors cached after first photo; no disk index",
    }
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("baseline","compare","production"))
    p.add_argument("--baseline-repo",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--baseline-report",type=Path)
    p.add_argument("--pugc",type=Path,help="Exact installed pugc executable for baseline or production")
    p.add_argument("--expect-version",help="Fail instead of measuring a different installed/source version")
    p.add_argument("--workers",type=int,default=1,choices=(1,2,3,4))
    args=p.parse_args()
    if args.action!="baseline" and not args.baseline_report:
        p.error("comparison needs the measured baseline report")
    if args.action=="compare" and (args.pugc or args.expect_version):
        p.error("compare is the in-process off-path photo experiment, not an installed command")
    data,manifest=verify_corpus()
    repo=args.baseline_repo.resolve()
    check_baseline(repo,data["baseline"])
    measured=read_catalog(repo)
    cases=list(expand(data))
    if any(str(i) not in measured[1]["rows"] for c in cases for i in c["accept"]):
        raise ValueError("A fixed label does not exist in the pinned atlas.")
    metadata={"schema":1,"method":args.action,**timing_env(repo,manifest)}
    with tempfile.TemporaryDirectory(prefix="atlas-search79-") as t:
        project=project_fixture(repo,Path(t),measured[0])
        metadata["project_fixture_sha256"] = sha(project)
        if args.action!="baseline":
            baseline=json.loads(args.baseline_report.read_bytes())
            for k in ("method","fixture_sha256","pinned_commit","measurements_sha256","labels_sha256","project_fixture_sha256"):
                if baseline[k]!=("baseline" if k=="method" else metadata[k]):
                    raise ValueError(f"The baseline report provenance does not match the current fixture: {k}")
            metadata["baseline_report_sha256"]=sha(args.baseline_report)
        if args.action=="compare":
            result=candidate_replay(args,cases,project,measured,metadata)
        else:
            target=repo if args.action=="baseline" else ROOT
            info,_,status=pugc(target,["capabilities"],executable=args.pugc,cwd=project.parent)
            version=(info.get("data") or {}).get("version")
            expected=args.expect_version or ("1.3.0+sector.17" if args.action=="baseline" else None)
            if status or not version or (expected is not None and version!=expected):
                raise ValueError(f"CLI version mismatch: expected {expected}, found {version}")
            metadata["version"]=version
            metadata["cli_runtime"]=runtime_atlas(target,args.pugc,project.parent)
            if metadata["cli_runtime"].get("version",version)!=version:
                raise ValueError("The adjacent installed Python does not match the invoked pugc version.")
            metadata["timing"]="fresh CLI process per query, including Python startup and atlas load"
            result=cli_replay(args,target,cases,project,measured)
    metadata["rows"]=result
    metadata["summary"]=summaries(result)
    if args.action!="baseline":
        metadata["gate"]=gate(baseline,metadata)
        metadata["text_release_gate"]=text_release_gate(baseline,metadata)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(dumps(metadata),encoding="utf8")
    print(dumps({k:v for k,v in metadata.items() if k in ("summary","gate")}),end="")


if __name__=="__main__":
    main()
