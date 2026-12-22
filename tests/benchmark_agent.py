"""Matched CLI transport/accounting probe; never infer model usage from CLI totals."""
import argparse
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
            "return_code_match": parsed.get("exit_code") == proc.returncode}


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
            "negative_control": rejected,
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, help="installed baseline CLI path")
    parser.add_argument("--pugc", required=True, help="installed candidate CLI path")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--events", type=Path, help="optional explicit JSONL observed author/seen/CLI events")
    parser.add_argument("--baseline-wheel-sha256", help="optional SHA-256 of baseline wheel artifact")
    parser.add_argument("--candidate-wheel-sha256", help="optional SHA-256 of candidate wheel artifact")
    parser.add_argument("--baseline-revision", help="source revision used to build baseline wheel")
    parser.add_argument("--candidate-revision", help="source revision used to build candidate wheel")
    args = parser.parse_args(argv)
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
        if runner is None:
            results.append({"id": spec["id"], "task_text": spec["task"], "status": "not_run",
                            "success": None, "reason": "scenario not implemented in this benchmark version"})
            continue
        try:
            result = runner(args.baseline, args.pugc, root, encoding)
            results.append(result)
            failed |= result.get("success") is not True
        except Exception as exc:
            failed = True
            results.append({"id": spec["id"], "task_text": spec["task"], "status": "failed",
                            "success": False, "failure": {"type": type(exc).__name__, "message": str(exc)},
                            "cost_per_success": None})
    report = {"version": 3, "scenario_set": "agent_scenarios_v1", "scenarios_sha256": hashlib.sha256(
                  SCENARIOS.read_bytes()).hexdigest(),
              "tokenizer": {"package": "tiktoken", "version": tiktoken.__version__,
                            "encoding": "o200k_base", "method": "encode_ordinary"},
              "host": {"platform": platform.platform(), "python": platform.python_version()},
              "benchmark_source_revision": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                                           capture_output=True, text=True).stdout.strip(),
              "wheel_sha256": {"baseline": args.baseline_wheel_sha256,
                               "candidate": args.candidate_wheel_sha256},
              "wheel_source_revisions": {"baseline": args.baseline_revision,
                                          "candidate": args.candidate_revision},
              "baseline_cli": cli_identity(args.baseline), "candidate_cli": cli_identity(args.pugc),
              "scenarios": results, "overall_score": None,
              "score_status": "undefined: fewer than five task scenarios; no model usage measured"}
    report["model_accounting"] = {"authored_tokens": None, "seen_tokens": None,
                                  "reason": "No model or actual authored/exposure event was instrumented.",
                                  "cli_transport_reported_separately": True}
    if args.events:
        report["model_accounting"]["observed_events"] = summarize_events(args.events, encoding)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(args.out), "completed": sum(r.get("success") is True for r in results),
                      "failed": sum(r.get("success") is False for r in results),
                      "not_run": sum(r.get("status") == "not_run" for r in results),
                      "score": None}, ensure_ascii=False))
    return 1 if failed else 0


def cli_identity(executable):
    proc = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=30)
    return {"path": executable, "exit_code": proc.returncode,
            "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}


if __name__ == "__main__":
    raise SystemExit(main())
