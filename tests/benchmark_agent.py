"""Matched CLI transport/accounting probe; never infer model usage from CLI totals."""
import argparse
from collections import Counter
import hashlib
import importlib.util
import inspect
import json
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "tests/agent_scenarios_v1.json"


def get_encoding():
    """Load the optional benchmark tokenizer only when this script actually runs."""
    try:
        import tiktoken
    except ImportError as exc:
        raise RuntimeError("Install the optional benchmark extra: pip install '.[benchmark]'") from exc
    return tiktoken, tiktoken.get_encoding("o200k_base")


def tokens(text, encoding):
    return len(encoding.encode_ordinary(text))


def cost_per_success(total_tokens, successes):
    return None if successes <= 0 else total_tokens / successes


def frozen_task(scenario_id):
    cases = json.loads(SCENARIOS.read_text(encoding="utf-8"))["scenarios"]
    return next(row["task"] for row in cases if row["id"] == scenario_id)


def summarize_events(path, encoding):
    """Count only explicitly recorded user/agent-visible text, by direction."""
    totals = {key: {"bytes": 0, "tokens": 0, "events": 0} for key in ("authored", "seen", "cli")}
    successes = set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("kind") not in totals or not isinstance(row.get("text"), str):
            raise ValueError(f"invalid event at line {line_no}")
        bucket = totals[row["kind"]]
        bucket["bytes"] += len(row["text"].encode("utf-8"))
        bucket["tokens"] += tokens(row["text"], encoding)
        bucket["events"] += 1
        if row.get("scenario_id") and row.get("success") is True:
            successes.add(row["scenario_id"])
    return {"totals": totals, "successes": sorted(successes)}


def invoke(exe, cwd, args, request, encoding, *, mode="json", expected=0):
    prefix = ["--agent"] if mode == "agent" else ["--json"]
    command = [exe, *prefix, *map(str, args)]
    started = time.perf_counter()
    proc = subprocess.run(command, cwd=cwd, input=request, capture_output=True, timeout=120)
    elapsed = time.perf_counter() - started
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid JSON from {command}: {stderr}") from exc
    if expected is not None and (proc.returncode != expected or parsed.get("exit_code") != expected):
        raise RuntimeError(f"unexpected CLI exit for {command}: code={proc.returncode}, response={parsed}, stderr={stderr}")
    request = request or b""
    return {"command": command, "mode": mode, "request_sha256": hashlib.sha256(request).hexdigest(),
            "request_bytes": len(request), "request_tokens": tokens(request.decode("utf-8", "replace"), encoding),
            "command_bytes": len(" ".join(command).encode("utf-8")),
            "command_tokens": tokens(" ".join(command), encoding),
            "stdout_bytes": len(proc.stdout), "stdout_tokens": tokens(stdout, encoding),
            "stderr_bytes": len(proc.stderr), "stderr_tokens": tokens(stderr, encoding),
            "stdout_sha256": hashlib.sha256(proc.stdout).hexdigest(),
            "stderr_sha256": hashlib.sha256(proc.stderr).hexdigest(),
            "seconds": round(elapsed, 6), "stdout": stdout, "data": parsed.get("data"),
            "status": parsed.get("status"), "process_exit_code": proc.returncode,
            "reported_exit_code": parsed.get("exit_code"),
            "return_code_match": parsed.get("exit_code") == proc.returncode,
                              "diagnostic_codes": [row.get("code") for row in parsed.get("diagnostics", [])]}


def decode_rows(table):
    missing = {tuple(item) for item in table.get("missing", ())}
    return [{**table.get("shared", {}), **{key: row[column] for column, key in enumerate(table["columns"])
                                           if (index, column) not in missing}}
            for index, row in enumerate(table["rows"])]


def source_fact(function, encoding):
    source = inspect.getsource(function)
    raw = source.encode("utf-8")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
            "o200k_tokens": tokens(source, encoding),
            "model_authorship_or_exposure": "not measured; deterministic harness source"}


def task_fact(task, encoding):
    raw = task.encode("utf-8")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
            "o200k_tokens": tokens(task, encoding), "model_authorship_or_exposure": "not measured"}


def profile_catalog():
    return json.loads((ROOT / "catalog/placement_profile.json").read_text(encoding="utf-8"))["objects"]


def normalize_wall(rows, profile, *, agent_view=False):
    if len(rows) != 8:
        raise AssertionError(f"expected 8 wall candidates; saw {len(rows)}")
    normalized = []
    for row in rows:
        original = profile[str(row["objectId"])]
        for key in ("name", "category", "weight"):
            if row.get(key) != original.get(key):
                raise AssertionError(f"catalog mismatch: {row['objectId']} {key}")
        if row.get("placement_status") != "listed":
            raise AssertionError("unlisted wall returned")
        if agent_view:
            cm = row.get("approx_cm")
            if not isinstance(cm, list) or len(cm) != 3:
                raise AssertionError("approximate dimensions missing")
            dimensions = row["approx_cm"]
        else:
            if not isinstance(row.get("dimensions_m"), list) or len(row["dimensions_m"]) != 3:
                raise AssertionError("dimensions missing")
            dimensions = [round(value * 100) for value in row["dimensions_m"]]
        if row.get("dimensions_source") not in ("catalog_sample", "complete_mesh"):
            raise AssertionError("dimensions provenance missing")
        if not agent_view and any(abs(a - b) > 0.5 for a, b in
                                  zip(dimensions, [round(value * 100) for value in row["dimensions_m"]], strict=True)):
            raise AssertionError("wrong dimensions conversion")
        expected_access = ("not_building" if original.get("category") not in
                           {"SmallHouse", "MediumHouse", "LargeHouse"} else "unknown")
        if row.get("building_access") != expected_access:
            raise AssertionError("placement constraint mismatch")
        normalized.append(({key: row.get(key) for key in
                            ("objectId", "name", "category", "weight", "placement_status", "building_access",
                             "prefer_native_scale", "mesh_available", "profile_id",
                             "profile_revision", "match_type")} |
                           {"approx_cm": dimensions, "dimensions_source": row["dimensions_source"]}))
    return normalized


def wall_scenario(baseline_exe, candidate_exe, root, encoding):
    task = frozen_task("select-wall")
    base = invoke(baseline_exe, root, ["search", "wall", "--compact", "--limit", "8"], None, encoding)
    candidate = invoke(candidate_exe, root, ["search", "wall", "--limit", "8"], None, encoding, mode="agent")
    canonical = normalize_wall(base["data"]["results"], profile_catalog())
    decoded = normalize_wall(decode_rows(candidate["data"]), profile_catalog(), agent_view=True)
    if base["data"]["total"] != candidate["data"]["total"]:
        raise AssertionError("candidate total does not match compact baseline")
    if base["data"].get("next_offset") != candidate["data"].get("next_offset"):
        raise AssertionError("candidate paging state does not match compact baseline")
    if decoded != canonical:
        raise AssertionError("agent/1 search did not round-trip the compact baseline fields")
    # Kept out of the primary comparison: historical uncompact transport only.
    full_transport = invoke(baseline_exe, root, ["search", "wall", "--limit", "8"], None, encoding)
    return {"id": "select-wall", "status": "completed", "success": True, "task_text": task,
            "authored_tokens": None, "seen_tokens": None,
            "task_source": task_fact(task, encoding),
            "baseline": base, "candidate": candidate,
            "transport_only": {"strategy": "uncompact full wall response; not primary baseline",
                               "cli_transport": transport([full_transport])},
            "validation": {"eight_catalog_rows_round_trip": True, "dimensions_provenance_preserved": True,
                           "all_selectable_fields_equal": True, "rows": canonical},
            "cli_transport": {"baseline": transport([base]), "candidate": transport([candidate])}}


def build_array_request(base_sha):
    fields = {"objectId": 12005, "assembly": "Colonnade", "at_cm": [50000, 51000, 1200]}
    operation = {"op": "array", "id": "post", "fields": fields,
                 "axes": [{"count": 2, "step_cm": [0, 600, 0]},
                          {"count": 50, "step_cm": [200, 0, 0]}]}
    return json.dumps({"schema": 1, "base_sha256": base_sha, "operations": [operation]},
                      separators=(",", ":")).encode("utf-8")


def build_explicit_array_request(base_sha):
    fields = {"objectId": 12005, "assembly": "Colonnade", "at_cm": [50000, 51000, 1200]}
    operations = [{"op": "add", "id": f"post-{row}-{column}",
                   "fields": {**fields, "at_cm": [50000 + 200 * column, 51000 + 600 * row, 1200]}}
                  for row in range(2) for column in range(50)]
    return json.dumps({"schema": 1, "base_sha256": base_sha, "operations": operations},
                      separators=(",", ":")).encode("utf-8")


def transport(calls):
    return {name: sum(call[f"{name}_bytes"] for call in calls) for name in ("request", "command", "stdout", "stderr")} | {
        "request_tokens": sum(call["request_tokens"] for call in calls),
        "command_tokens": sum(call["command_tokens"] for call in calls),
        "stdout_tokens": sum(call["stdout_tokens"] for call in calls),
        "stderr_tokens": sum(call["stderr_tokens"] for call in calls),
        "calls": len(calls)}


def traced_cli(executable, trace_path, directory):
    """CLI proxy: preserve argv/stdin/stdout/stderr while recording transport and file evidence."""
    path = directory / "pugc-trace"
    source = f'''#!{sys.executable}
import hashlib,json,subprocess,sys
from pathlib import Path
import tiktoken
EXE={str(executable)!r}
TRACE={str(trace_path)!r}
ENC=tiktoken.get_encoding("o200k_base")
args=sys.argv[1:]
stdin=sys.stdin.buffer.read()
def tok(data): return len(ENC.encode_ordinary(data.decode("utf-8","replace")))
files=[]
for item in args:
    p=Path(item)
    if p.is_file():
        data=p.read_bytes()
        row={{"argument":item,"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest(),"kind":p.suffix.lower()}}
        if p.suffix.lower()==".json": row["tokens"]=tok(data)
        if p.suffix.lower()==".png":
            try:
                from PIL import Image
                with Image.open(p) as im: row["dimensions_px"]=list(im.size)
            except Exception: pass
        files.append(row)
run=subprocess.run([EXE,*args],input=stdin,capture_output=True,cwd=Path.cwd())
try:
    parsed=json.loads(run.stdout)
except ValueError:
    parsed={{}}
record={{"args":args,"request_bytes":len(stdin),"request_tokens":tok(stdin),
        "request_sha256":hashlib.sha256(stdin).hexdigest(),"file_inputs":files,
        "reported_exit_code":parsed.get("exit_code"),
        "diagnostic_codes":[x.get("code") for x in parsed.get("diagnostics",[])],
        "stdout_bytes":len(run.stdout),"stdout_tokens":tok(run.stdout),"stderr_bytes":len(run.stderr),
        "stderr_tokens":tok(run.stderr),"stdout_sha256":hashlib.sha256(run.stdout).hexdigest(),
        "stderr_sha256":hashlib.sha256(run.stderr).hexdigest(),"return_code":run.returncode,
        "stdout":run.stdout.decode("utf-8","replace")}}
with open(TRACE,"a",encoding="utf-8") as f: f.write(json.dumps(record,ensure_ascii=False)+"\\n")
sys.stdout.buffer.write(run.stdout); sys.stderr.buffer.write(run.stderr); raise SystemExit(run.returncode)
'''
    path.write_text(source, encoding="utf-8")
    path.chmod(0o755)
    return str(path), source


def file_inventory(root):
    files = []
    for path in sorted(Path(root).rglob("*")):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        row = {"relative_path": str(path.relative_to(root)), "bytes": len(raw),
               "sha256": hashlib.sha256(raw).hexdigest(), "suffix": path.suffix.lower()}
        if path.suffix.lower() == ".png":
            try:
                from PIL import Image
                with Image.open(path) as image:
                    row["dimensions_px"] = list(image.size)
            except ImportError:
                row["dimensions_px"] = None
        files.append(row)
    return files


GATE_INPUTS = ("base.json", "parts.zip", "checks.json", "empty.json", "blocked.json",
               "empty.pugc", "empty.pugc.json", "blocked.pugc", "blocked.pugc.json")
PIXEL_INPUTS = ("parts.zip", "named.pugc", "named.pugc.json", "bare.pugc", "camera.json", "checks.json")


def read_json(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def exact_files(a, b, names):
    for name in names:
        if (a / name).read_bytes() != (b / name).read_bytes():
            raise AssertionError(f"Exact bytes differ: {name}")


def pair_fact(branch, relative):
    map_path = branch / relative
    receipt = map_path.with_suffix(".pugc.json")
    map_sha = sha(map_path)
    if read_json(receipt)["pugc_sha256"] != map_sha:
        raise AssertionError(f"Sidecar does not identify the published map: {relative}")
    return {"map_sha256": map_sha, "receipt_sha256": sha(receipt)}


def gate_validation(common, a, b):
    exact_files(common, a, GATE_INPUTS)
    exact_files(common, b, GATE_INPUTS)
    exact_files(a, b, ("imported.json", "repair.json"))
    rows = {}
    for phase, statuses, code in (("empty", ["pass", "pass"], 0), ("blocked", ["pass", "fail"], 2),
                                   ("corrected", ["pass", "pass"], 0)):
        map_name = f"{phase}.pugc"
        exact_files(a, b, (map_name, map_name + ".json"))
        facts = pair_fact(a, map_name)
        for branch in (a, b):
            report = read_json(branch / (phase + ".verify.json"))
            checks = report["data"]["checks"]
            if (report["exit_code"] != code or report["data"]["pugc_sha256"] != facts["map_sha256"]
                    or [x["status"] for x in checks] != statuses or checks[0]["gap_cm"] != 600):
                raise AssertionError(f"Gate verification did not match expected outcome for {phase}")
            if phase == "blocked" and ([x["instance_id"] for x in checks[1]["obstacles"]] != ["blocker"]
                                       or checks[1]["obstacle_count"] != 1):
                raise AssertionError("Gate should identify exactly the blocker")
        rows[phase] = {**facts, "map_and_receipt_exact": True, "verify_exit": code, "checks": statuses, "gap_cm": 600}
    return {"same_task_script_and_input_assets": True, "same_imported_project_and_repair_bytes": True,
            "shared_input_sha256": {name: sha(common / name) for name in GATE_INPUTS}, "stages": rows}


def pixel_validation(common, a, b):
    exact_files(common, a, PIXEL_INPUTS)
    exact_files(common, b, PIXEL_INPUTS)
    inputs = {name: sha(common / name) for name in PIXEL_INPUTS}
    if inputs["bare.pugc"] != inputs["named.pugc"] or (common / "bare.pugc.json").exists():
        raise AssertionError("Named and receipt-free pixel source must share the same unchanged binary")
    rows = {}
    for mode, before_id, after_id in (("named", "front", "rear"), ("bare", "objects[1]", "objects[0]")):
        relative = f"{mode}/fixed.pugc"
        exact_files(a, b, (relative, relative + ".json", f"{mode}/position.json"))
        pair = pair_fact(a, relative)
        if mode == "bare":
            exact_files(a, b, ("bare/bare-fixed.pugc",))
            for branch in (a, b):
                if ((branch / "bare/bare-fixed.pugc.json").exists()
                        or sha(branch / "bare/bare-fixed.pugc") != pair["map_sha256"]):
                    raise AssertionError("Receipt-free repaired render uses unexpected source")
        ref_facts = {}
        for phase, wanted, source, record in (
                ("before", before_id, inputs[mode + ".pugc"], 1),
                ("after", after_id, pair["map_sha256"], 0)):
            for branch in (a, b):
                hit = read_json(branch / f"{mode}/{phase}.hit.json")
                data = hit["data"]
                if (hit["exit_code"] != 0 or data["kind"] != "placement" or data["object_id"] != 12005
                        or data["instance_id"] != wanted or data["pixel"] != [96, 54]
                        or data["source_ref"] != {"pugc_sha256": source, "record_index": record}):
                    raise AssertionError(f"Unexpected {mode} {phase} pixel reference")
            ref_facts[phase] = {"instance_id": wanted, "object_id": 12005,
                                "pugc_sha256": source, "record_index": record, "pixel": [96, 54]}
        for branch in (a, b):
            verify = read_json(branch / f"{mode}/fixed.verify.json")
            data = verify["data"]
            if (verify["exit_code"] != 0 or data["pugc_sha256"] != pair["map_sha256"]
                    or [row["status"] for row in data["checks"]] != ["pass"]):
                raise AssertionError(f"Pixel repair did not pass independent saved-map verification ({mode})")
        rows[mode] = {**pair, "map_and_receipt_exact": True, "final_check": "pass", **ref_facts}
    return {"same_task_script_and_input_assets": True, "shared_input_sha256": inputs, "modes": rows,
            "renderer_byte_identity_required": False}


def run_example_pair(kind, script_path, baseline_exe, candidate_exe, root, encoding, *, chromium=None):
    scenario_id = "clear-gate" if kind == "clear" else "pixel-pick"
    task = frozen_task(scenario_id)
    with tempfile.TemporaryDirectory(prefix=f"pugc-{kind}-", dir=root) as td:
        work = Path(td)
        script_file = Path(script_path)
        source_bytes = script_file.read_bytes()
        source_fact_row = {"sha256": hashlib.sha256(source_bytes).hexdigest(), "bytes": len(source_bytes),
                           "o200k_tokens": tokens(source_bytes.decode("utf-8"), encoding),
                           "source_shared_by_both": True, "model_authorship_or_exposure": "not measured"}
        common = work / "common"
        t0 = time.perf_counter()
        setup = subprocess.run([sys.executable, str(script_file), "--work", str(common),
                                "--pugc", baseline_exe, "--prepare-only"], cwd=ROOT,
                               capture_output=True, text=True, timeout=180)
        if setup.returncode:
            raise RuntimeError(f"Shared fixture preparation failed: {setup.stderr[-1500:]}")
        prepared_s = round(time.perf_counter() - t0, 6)
        variants = []
        directories = []
        for label, executable in (("baseline", baseline_exe), ("candidate", candidate_exe)):
            directory = work / label
            directory.mkdir()
            directories.append(directory)
            trace_path = directory / "cli_trace.jsonl"
            shim, _ = traced_cli(executable, trace_path, work)
            command = [sys.executable, str(script_file), "--work", str(directory), "--pugc", shim,
                       "--fixture-from", str(common)]
            if kind == "pixel":
                command.extend(("--base-pugc", shim))
            if chromium:
                command.extend(("--chromium", str(chromium)))
            process = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=600)
            trace = ([json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
                     if trace_path.exists() else [])
            if process.returncode:
                failure_text = process.stdout + process.stderr + "\n" + "\n".join(
                    row.get("stdout", "") for row in trace)
                if kind == "pixel" and ("chromium_unavailable" in failure_text or
                                          "BrowserType.launch" in failure_text):
                    return {"id": scenario_id, "status": "unavailable", "success": None,
                            "task_text": task, "task_source": task_fact(task, encoding),
                            "source": source_fact_row, "authored_tokens": None, "seen_tokens": None,
                            "availability": {"chromium": str(chromium), "reason": failure_text[-2500:]},
                            label: {"trace": trace, "files": file_inventory(directory)},
                            "images": {"original_frame_artifacts": [], "model_image_exposure": None,
                                       "token_conversion": "not performed"},
                            "input_assets_unavailable": ["functional Chromium executable required to create original frame"]}
                raise RuntimeError(f"{label} example failed: {process.stdout[-2000:]} {process.stderr[-2000:]}")
            metrics = json.loads(process.stdout)
            if not trace or any(row["return_code"] != row["reported_exit_code"] for row in trace):
                raise AssertionError(f"{label} example CLI exit/response mismatch")
            inventory = file_inventory(directory)
            file_input_bytes = sum(f["bytes"] for event in trace for f in event["file_inputs"])
            file_input_tokens = sum(f.get("tokens", 0) for event in trace for f in event["file_inputs"])
            variants.append({"metrics": metrics, "trace": trace, "files": inventory,
                             "cli_transport": {"calls": len(trace),
                                "request_bytes": sum(x["request_bytes"] for x in trace) + file_input_bytes,
                                "request_file_bytes": file_input_bytes,
                                "request_tokens": sum(x["request_tokens"] for x in trace) + file_input_tokens,
                                "stdout_bytes": sum(x["stdout_bytes"] for x in trace),
                                "stdout_tokens": sum(x["stdout_tokens"] for x in trace),
                                "stderr_bytes": sum(x["stderr_bytes"] for x in trace),
                                "stderr_tokens": sum(x["stderr_tokens"] for x in trace)}})
        validation = (gate_validation if kind == "clear" else pixel_validation)(common, *directories)
        images = [{"label": label, "files": [x for x in variant["files"] if x["suffix"] == ".png"]}
                  for label, variant in zip(("baseline", "candidate"), variants, strict=True)]
        return {"id": scenario_id, "status": "completed", "success": True, "task_text": task,
                "task_source": task_fact(task, encoding), "source": source_fact_row,
                "authored_tokens": None, "seen_tokens": None,
                "baseline": variants[0], "candidate": variants[1], "validation": validation,
                "images": {"original_frame_artifacts": images, "model_image_exposure": None,
                           "token_conversion": "not performed"},
                "input_assets_unavailable": [], "shared_fixture_setup_seconds": prepared_s}


def verify_array_project(path):
    project = json.loads(path.read_text(encoding="utf-8"))
    placements = project.get("instances", [])
    if len(placements) != 100:
        raise AssertionError(f"expected 100 placements, saw {len(placements)}")
    rows = []
    for row in range(2):
        for col in range(50):
            placement = placements[row * 50 + col]
            expected = {"x": 50000 + col * 200, "y": 51000 + row * 600, "z": 1200}
            if placement.get("id") != f"post-{row}-{col}":
                raise AssertionError("placement ordering/ID mismatch")
            if placement["spawnTransform"]["translation"] != expected:
                raise AssertionError("placement coordinate mismatch")
            for key, value in (("objectId", 12005), ("assembly", "Colonnade"), ("zone", "near")):
                if placement.get(key) != value:
                    raise AssertionError(f"metadata mismatch: {key}")
            rows.append({"id": placement["id"], "objectId": placement["objectId"],
                         "assembly": placement["assembly"], "zone": placement["zone"],
                         "translation": placement["spawnTransform"]["translation"],
                         "rotation": placement["spawnTransform"]["rotation"],
                         "scale3D": placement["spawnTransform"]["scale3D"]})
    return rows


def array_scenario(baseline_exe, candidate_exe, root, encoding):
    task = frozen_task("place-array")
    with tempfile.TemporaryDirectory(prefix="pugc-array-", dir=root) as td:
        work = Path(td)
        setup = invoke(baseline_exe, work, ["init", "base.json", "--name", "Colonnade"], None, encoding)
        base_bytes = (work / "base.json").read_bytes()
        request = build_array_request(setup["data"]["project_sha256"])
        variants = []
        for name, executable, mode in (("baseline", baseline_exe, "json"), ("candidate", candidate_exe, "agent")):
            branch = work / name
            branch.mkdir()
            (branch / "base.json").write_bytes(base_bytes)
            applied = invoke(executable, branch, ["compose", "base.json", "-", "--out", "layout.pugc"],
                             request, encoding, mode=mode)
            imported = invoke(executable, branch, ["import", "layout.pugc", "layout.json"], None,
                              encoding, mode=mode)
            normalized = verify_array_project(branch / "layout.json")
            binary = (branch / "layout.pugc").read_bytes()
            receipt = (branch / "layout.pugc.json").read_bytes()
            variants.append({"mode": mode, "calls": [applied, imported], "normalized": normalized,
                             "map_sha256": hashlib.sha256(binary).hexdigest(), "map_bytes": len(binary),
                             "receipt_sha256": hashlib.sha256(receipt).hexdigest(), "receipt_bytes": len(receipt),
                             "artifacts": (binary, receipt)})
        exact = variants[0]["artifacts"] == variants[1]["artifacts"]
        if not exact or variants[0]["normalized"] != variants[1]["normalized"]:
            raise AssertionError("baseline and candidate changed the serialized layout or receipt")
        # The long 100-add recipe remains a separate transport-only observation.
        explicit = build_explicit_array_request(setup["data"]["project_sha256"])
        explicit_dir = work / "transport-only-explicit"
        explicit_dir.mkdir()
        (explicit_dir / "base.json").write_bytes(base_bytes)
        explicit_result = invoke(baseline_exe, explicit_dir,
                                 ["compose", "base.json", "-", "--out", "layout.pugc"], explicit, encoding)
        explicit_import = invoke(baseline_exe, explicit_dir, ["import", "layout.pugc", "layout.json"], None, encoding)
        explicit_rows = verify_array_project(explicit_dir / "layout.json")
        explicit_pair = ((explicit_dir / "layout.pugc").read_bytes(),
                         (explicit_dir / "layout.pugc.json").read_bytes())
        if explicit_pair != variants[0]["artifacts"] or explicit_rows != variants[0]["normalized"]:
            raise AssertionError("transport-only 100-add result diverged from the compact array")
        for variant in variants:
            variant.pop("artifacts")
    return {"id": "place-array", "status": "completed", "success": True, "task_text": task,
            "authored_tokens": None, "seen_tokens": None,
            "task_source": task_fact(task, encoding),
            "source": source_fact(build_array_request, encoding),
            "shared_input": {"base_sha256": setup["data"]["project_sha256"],
                             "base_bytes_sha256": hashlib.sha256(base_bytes).hexdigest(),
                             "request_sha256": hashlib.sha256(request).hexdigest(),
                             "request_bytes_same_for_both": True},
            "baseline": variants[0], "candidate": variants[1],
            "transport_only": {"strategy": "100 explicit add operations; not primary baseline",
                               "source": source_fact(build_explicit_array_request, encoding),
                               "cli_transport": transport([explicit_result, explicit_import]),
                               "same_map_and_receipt": True},
            "validation": {"100_records_order_pose_metadata_equal": True,
                           "pugc_bytes_equal": exact, "receipt_bytes_equal": exact},
            "cli_transport": {"baseline": transport(variants[0]["calls"]),
                              "candidate": transport(variants[1]["calls"]),
                              "shared_setup_not_charged_to_either": transport([setup])}}


def build_shift_requests(project_sha):
    updates = [{"op": "update", "id": f"post-1-{index}",
                "fields": {"at_cm": [50000 + 200 * index, 51700, 1200]}}
               for index in range(50)]
    selected = [{"op": "transform_set", "select": {"assembly": "Colonnade",
                "bounds_cm": [49000, 51500, 0, 61000, 51700, 3000], "by": "pivot"},
                "expect_count": 50, "translate_cm": [0, 100, 0]}]
    return (json.dumps({"schema": 1, "base_sha256": project_sha, "operations": updates},
                       separators=(",", ":")).encode(),
            json.dumps({"schema": 1, "base_sha256": project_sha, "operations": selected},
                       separators=(",", ":")).encode())


def shift_scenario(baseline_exe, candidate_exe, root, encoding):
    task = frozen_task("shift-row")
    with tempfile.TemporaryDirectory(prefix="pugc-shift-", dir=root) as td:
        work = Path(td)
        setup = invoke(baseline_exe, work, ["init", "base.json", "--name", "Colonnade"], None, encoding)
        recipe = build_array_request(setup["data"]["project_sha256"])
        invoke(baseline_exe, work, ["compose", "base.json", "-", "--out", "layout.pugc"], recipe, encoding)
        imported = invoke(baseline_exe, work, ["import", "layout.pugc", "layout.json"], None, encoding)
        original_bytes = (work / "layout.json").read_bytes()
        project_sha = imported["data"]["project_sha256"]
        baseline_request, candidate_request = build_shift_requests(project_sha)
        variants = []
        for name, exe, mode, body in (("baseline", baseline_exe, "json", baseline_request),
                                      ("candidate", candidate_exe, "agent", candidate_request)):
            branch = work / name
            branch.mkdir()
            (branch / "layout.json").write_bytes(original_bytes)
            result = invoke(exe, branch, ["compose", "layout.json", "-", "--out", "shifted.pugc"], body,
                            encoding, mode=mode)
            output_project = invoke(exe, branch, ["import", "shifted.pugc", "shifted.json"], None,
                                    encoding, mode=mode)
            rows = verify_shift_project(branch / "shifted.json")
            variants.append({"mode": mode, "calls": [result, output_project], "rows": rows,
                             "map": (branch / "shifted.pugc").read_bytes(),
                             "receipt": (branch / "shifted.pugc.json").read_bytes()})
        exact = variants[0]["map"] == variants[1]["map"] and variants[0]["receipt"] == variants[1]["receipt"]
        if not exact or variants[0]["rows"] != variants[1]["rows"]:
            raise AssertionError("transform_set output does not match 50 explicit updates byte-for-byte")
        pair = {f"{key}_sha256": hashlib.sha256(variants[0][key]).hexdigest() for key in ("map", "receipt")}
        for variant in variants:
            variant.pop("map"); variant.pop("receipt")

        # Negative evidence: tamper with the candidate's expected selection size.
        tampered = json.loads(candidate_request)
        tampered["operations"][0]["expect_count"] = 49
        rejected = invoke(candidate_exe, work, ["compose", "layout.json", "-", "--out", "tampered.pugc"],
                          json.dumps(tampered, separators=(",", ":")).encode(), encoding,
                          mode="agent", expected=None)
        if (work / "tampered.pugc").exists() or (work / "layout.json").read_bytes() != original_bytes:
            raise AssertionError("tampered selection modified or published a map")
        negative_pass = (rejected["process_exit_code"] == 1 and rejected["reported_exit_code"] == 1 and
                         rejected["return_code_match"] and (work / "tampered.pugc").exists() is False)
    return {"id": "shift-row", "status": "completed" if negative_pass else "failed",
            "success": negative_pass, "task_text": task,
            "authored_tokens": None, "seen_tokens": None,
            "task_source": task_fact(task, encoding),
            "source": source_fact(build_shift_requests, encoding),
            "shared_input": {"project_sha256": project_sha,
                             "same_pre_shift_project_bytes_for_both": True},
            "baseline": {"calls": variants[0]["calls"], "validated_rows": len(variants[0]["rows"])},
            "candidate": {"calls": variants[1]["calls"], "validated_rows": len(variants[1]["rows"])},
            "validation": {"only_far_50_y_shifted": True, "all_100_ordered_records_equal": True,
                           "map_and_receipt_equal": exact,
                           "tampered_expected_count_rejected": rejected["reported_exit_code"] == 1,
                           "tampered_process_exit_code_nonzero": rejected["process_exit_code"] == 1,
                           "tampered_output_not_written": True, "input_unchanged": True},
            "output_pair": pair, "negative_control": rejected,
            "cli_transport": {"baseline": transport(variants[0]["calls"]),
                              "candidate": transport(variants[1]["calls"]),
                              "negative": transport([rejected])}}


def verify_shift_project(path):
    rows = json.loads(path.read_text(encoding="utf-8"))["instances"]
    if len(rows) != 100:
        raise AssertionError("expected 100 placements after shift")
    for index, item in enumerate(rows):
        row, column = divmod(index, 50)
        expected = {"x": 50000 + 200 * column, "y": 51000 + 600 * row + (100 if row else 0), "z": 1200}
        if item["id"] != f"post-{row}-{column}" or item["spawnTransform"]["translation"] != expected:
            raise AssertionError(f"unexpected shifted placement at index {index}")
    return rows


def public_report(report):
    """Allowlist numeric facts, digests and controlled outcome labels; never copy raw traces."""
    results = []
    for scenario in report["scenarios"]:
        case = scenario["id"]
        row = {k: scenario[k] for k in ("id", "status", "success")}
        for key in ("task_source", "source"):
            if key in scenario:
                row[key] = {k: scenario[key][k] for k in ("sha256", "bytes", "o200k_tokens")}
        if "failure" in scenario:
            row["failure"] = {"type": scenario["failure"]["type"]}
        if "shared_input" in scenario:
            row["shared_input"] = scenario["shared_input"]
        if "cli_transport" in scenario:
            row["cli_transport"] = scenario["cli_transport"]
        if "validation" in scenario:
            row["validation"] = {key: value for key, value in scenario["validation"].items() if key != "rows"}
            if case == "select-wall":
                rows = scenario["validation"]["rows"]
                row["validation"]["object_ids"] = [item["objectId"] for item in rows]
                row["validation"]["canonical_rows_sha256"] = hashlib.sha256(json.dumps(
                    rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        if case == "place-array" and scenario.get("success"):
            row["output_pair"] = {key: scenario["baseline"][key] for key in ("map_sha256", "receipt_sha256")}
        if "output_pair" in scenario:
            row["output_pair"] = scenario["output_pair"]
        if "negative_control" in scenario:
            row["negative_control"] = {key: scenario["negative_control"][key] for key in (
                "request_sha256", "process_exit_code", "reported_exit_code", "diagnostic_codes")}
        for label in ("baseline", "candidate"):
            side = scenario.get(label)
            if not side:
                continue
            calls = side.get("trace") or side.get("calls") or ([side] if "request_sha256" in side else [])
            fact = {
                "process_exit_counts": dict(sorted(Counter(str(c.get("return_code", c.get("process_exit_code")))
                                                          for c in calls).items())),
                "reported_exit_counts": dict(sorted(Counter(str(c.get("reported_exit_code")) for c in calls).items())),
                "diagnostic_codes": sorted({code for c in calls for code in c.get("diagnostic_codes", []) if code}),
            }
            if case not in {"clear-gate", "pixel-pick"}:
                fact["request_sha256"] = [c["request_sha256"] for c in calls if c["request_bytes"]]
                fact["stdout_sha256"] = [c["stdout_sha256"] for c in calls]
            if "cli_transport" in side:
                fact["cli_transport"] = side["cli_transport"]
            if case == "pixel-pick" and scenario.get("success"):
                fact["frames"] = {f["relative_path"]: {key: f[key] for key in ("sha256", "bytes", "dimensions_px")}
                                  for f in side["files"] if f["relative_path"] in {
                                      f"{mode}/{phase}.png" for mode in ("named", "bare")
                                      for phase in ("before", "after")}}
                fact["index_bytes"] = {mode: side["metrics"][mode]["index_bytes"] for mode in ("named", "bare")}
            row[label] = fact
        results.append(row)
    return {"schema": 1, "scenario_set": report["scenario_set"],
            "scenarios_sha256": report["scenarios_sha256"], "tokenizer": report["tokenizer"],
            "environment": report["environment"], "benchmark_source_revision": report["benchmark_source_revision"],
            "wheel_sha256": report["wheel_sha256"], "wheel_source_revisions": report["wheel_source_revisions"],
            "completed": sum(row["success"] is True for row in results), "expected": len(results),
            "authored_tokens": None, "seen_tokens": None, "exact_billing": None, "model_image_exposure": None,
            "overall_score": None, "scenarios": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, help="installed baseline CLI path")
    parser.add_argument("--pugc", required=True, help="installed candidate CLI path")
    parser.add_argument("--out", type=Path, required=True, help="Private full traces; do not publish raw")
    parser.add_argument("--public-out", type=Path, help="Write only the allowlisted transport/verification facts")
    parser.add_argument("--events", type=Path, help="optional explicit JSONL observed author/seen/CLI events")
    parser.add_argument("--baseline-wheel-sha256", help="optional SHA-256 of baseline wheel artifact")
    parser.add_argument("--candidate-wheel-sha256", help="optional SHA-256 of candidate wheel artifact")
    parser.add_argument("--baseline-revision", help="source revision used to build baseline wheel")
    parser.add_argument("--candidate-revision", help="source revision used to build candidate wheel")
    parser.add_argument("--clear-pugc", required=True, help="separate #20 candidate wheel executable")
    parser.add_argument("--pixel-pugc", required=True, help="separate #26 candidate wheel executable")
    parser.add_argument("--clear-wheel-sha256")
    parser.add_argument("--pixel-wheel-sha256")
    parser.add_argument("--chromium", type=Path, default=Path("/usr/bin/chromium"))
    args = parser.parse_args(argv)
    if args.public_out is not None and args.out.resolve() == args.public_out.resolve():
        parser.error("--out and --public-out must be different files")
    try:
        tiktoken, encoding = get_encoding()
    except RuntimeError as exc:
        parser.error(str(exc))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    root = args.out.parent.resolve()
    scenarios = json.loads(SCENARIOS.read_text(encoding="utf-8"))["scenarios"]
    implementations = {"select-wall": wall_scenario, "place-array": array_scenario, "shift-row": shift_scenario}
    results = []
    failed = False
    for spec in scenarios:
        runner = implementations.get(spec["id"])
        if spec["id"] == "clear-gate":
            try:
                result = run_example_pair("clear", ROOT / "examples/clear_volume/demo.py", args.baseline,
                                          args.clear_pugc, root, encoding)
                result["candidate_wheel_sha256"] = args.clear_wheel_sha256
                result["candidate_source_revision"] = "ca3fcc4"
                results.append(result)
            except Exception as exc:
                failed = True
                results.append({"id": spec["id"], "status": "failed", "success": False,
                                "failure": {"type": type(exc).__name__, "message": str(exc)}})
            continue
        if spec["id"] == "pixel-pick":
            try:
                result = run_example_pair("pixel", ROOT / "examples/pixel_pick/demo.py", args.baseline,
                                          args.pixel_pugc, root, encoding, chromium=args.chromium)
                result["candidate_wheel_sha256"] = args.pixel_wheel_sha256
                result["candidate_source_revision"] = "429d34f"
                results.append(result)
            except Exception as exc:
                failed = True
                results.append({"id": spec["id"], "status": "failed", "success": False,
                                "failure": {"type": type(exc).__name__, "message": str(exc)}})
            continue
        if runner is None:
            results.append({"id": spec["id"], "task_text": spec["task"], "status": "not_run",
                            "success": None, "reason": "scenario not implemented in this benchmark version"})
            continue
        try:
            result = runner(args.baseline, args.pugc, root, encoding)
            results.append(result)
            failed |= result.get("status") == "failed"
        except Exception as exc:
            failed = True
            results.append({"id": spec["id"], "task_text": spec["task"], "status": "failed",
                            "success": False, "failure": {"type": type(exc).__name__, "message": str(exc)},
                            "cost_per_success": None})
    browser = subprocess.run([str(args.chromium), "--version"], capture_output=True, text=True, timeout=30) \
        if args.chromium.is_file() else None
    browser_line = browser.stdout.strip() if browser and browser.returncode == 0 else ""
    import re
    browser_build = re.search(r"(?:Google Chrome for Testing|Google Chrome|Chromium) ([0-9.]+)", browser_line)
    report = {"version": 4, "scenario_set": "agent_scenarios_v1", "scenarios_sha256": hashlib.sha256(
                  SCENARIOS.read_bytes()).hexdigest(),
              "tokenizer": {"package": "tiktoken", "version": tiktoken.__version__,
                            "encoding": "o200k_base", "method": "encode_ordinary"},
              "host": {"platform": platform.platform(), "python": platform.python_version()},
              "environment": {"python": platform.python_version(), "os": platform.system(),
                              "chromium_version": browser_build[1] if browser_build else None},
              "benchmark_source_revision": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                                           capture_output=True, text=True).stdout.strip(),
              "wheel_sha256": {"baseline": args.baseline_wheel_sha256,
                               "candidate": args.candidate_wheel_sha256,
                               "clear_gate": args.clear_wheel_sha256, "pixel_pick": args.pixel_wheel_sha256},
              "wheel_source_revisions": {"baseline": args.baseline_revision,
                                          "candidate": args.candidate_revision,
                                          "clear_gate": "ca3fcc4f6bc0c5faea5efafc91c667d89f5908c4",
                                          "pixel_pick": "429d34f4245f1037f1a4a2e472763b0b0783018d"},
              "baseline_cli": cli_identity(args.baseline), "candidate_cli": cli_identity(args.pugc),
              "clear_gate_cli": cli_identity(args.clear_pugc), "pixel_pick_cli": cli_identity(args.pixel_pugc),
              "scenarios": results, "overall_score": None,
              "score_status": "undefined: CLI evidence only; no model usage measured"}
    report["model_accounting"] = {"authored_tokens": None, "seen_tokens": None, "exact_billing": None,
                                  "reason": "No model or actual authored/exposure event was instrumented.",
                                  "cli_transport_reported_separately": True}
    if args.events:
        report["model_accounting"]["observed_events"] = summarize_events(args.events, encoding)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.public_out is not None:
        args.public_out.parent.mkdir(parents=True, exist_ok=True)
        args.public_out.write_text(json.dumps(public_report(report), ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")
    print(json.dumps({"report": str(args.out), "completed": sum(r.get("success") is True for r in results),
                      "failed": sum(r.get("success") is False for r in results),
                      "not_run": sum(r.get("status") == "not_run" for r in results),
                      "score": None}, ensure_ascii=False))
    return 1 if failed or any(row["success"] is not True for row in results) else 0


def cli_identity(executable):
    proc = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=30)
    return {"path": executable, "exit_code": proc.returncode,
            "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}


if __name__ == "__main__":
    raise SystemExit(main())
