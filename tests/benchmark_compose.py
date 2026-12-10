"""Compare explicit edits and a checked layout on the same 100 native placements."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter


def compact(value):
    return json.dumps(value, separators=(",", ":")).encode()


def run_workflow(executable, directory, meshes, base, *, composed):
    project = directory / "project.json"
    binary, receipt = directory / "map.pugc", directory / "map.pugc.json"
    project.write_bytes(base)
    binary.unlink(missing_ok=True)
    receipt.unlink(missing_ok=True)
    replies = []

    def call(*args, request=None):
        result = subprocess.run([executable, "--json", *args], cwd=directory, input=request,
                                capture_output=True, timeout=60)
        if result.returncode:
            raise RuntimeError(result.stdout.decode() + result.stderr.decode())
        replies.append(len(result.stdout))
        return json.loads(result.stdout)["data"]

    started = perf_counter()
    revision = call("inspect", "project.json")["project_sha256"]
    fields = {"objectId": 12005, "assembly": "Colonnade", "at_cm": [50000, 51000, 1200]}
    array = {"op": "array", "id": "post", "fields": fields,
             "axes": [{"count": 2, "step_cm": [0, 600, 0]}, {"count": 50, "step_cm": [200, 0, 0]}]}
    checks = [{"id": "aisle", "type": "gap", "anchor": "post-0-0", "other": "post-1-0",
               "axis": "+Y", "expected_cm": 543.77, "tolerance_cm": .1},
              {"id": "envelope", "type": "bounds", "ids": ["post-0-0", "post-1-49"],
               "expected_cm": [[49963.77, 50988.98, 1090.56], [59820, 51645.20, 1386.42]],
               "tolerance_cm": .1}]
    if composed:
        recipe = compact({"schema": 1, "base_sha256": revision, "operations": [array], "checks": checks})
        args = ("compose", "project.json", "-", "--meshes", meshes)
        preview = call(*args, request=recipe)
        verified = call(*args, "--out", "map.pugc", request=recipe)
        assert preview["pugc_sha256"] == verified["pugc_sha256"] and project.read_bytes() == base
        request_bytes = len(recipe)
    else:
        ops = [{"op": "add", "id": f"post-{row}-{column}",
                "fields": {**fields, "at_cm": [50000 + column * 200, 51000 + row * 600, 1200]}}
               for row in range(2) for column in range(50)]
        edits = compact({"schema": 1, "base_sha256": revision, "operations": ops})
        conditions = compact({"schema": 1, "checks": checks})
        (directory / "edit.json").write_bytes(edits)
        (directory / "checks.json").write_bytes(conditions)
        call("edit", "project.json", "edit.json", "--dry-run")
        call("edit", "project.json", "edit.json")
        call("build", "project.json", "map.pugc")
        verified = call("verify", "map.pugc", "checks.json", "--meshes", meshes)
        request_bytes = len(edits) + len(conditions)
    assert [row["status"] for row in verified["checks"]] == ["pass", "pass"]
    pair = (binary.read_bytes(), receipt.read_bytes())
    assert sha256(pair[0]).hexdigest() == verified["pugc_sha256"]
    return {"calls": len(replies), "request_bytes": request_bytes, "response_bytes": sum(replies),
            "seconds": round(perf_counter() - started, 3)}, pair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--meshes", required=True, type=Path, help="Verified small or full mesh pack")
    parser.add_argument("--pugc", default="pugc", help="Current installed executable")
    parser.add_argument("--baseline", help="Previous installed executable (default: current explicit-edit commands)")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    meshes = args.meshes.resolve()
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        subprocess.run([args.pugc, "init", "project.json", "--name", "Colonnade"], cwd=directory, check=True)
        base = (directory / "project.json").read_bytes()
        results = {"explicit": [], "compose": []}
        for i in range(args.runs):
            pairs = []
            for name in (("explicit", "compose") if i % 2 == 0 else ("compose", "explicit")):
                executable = (args.baseline or args.pugc) if name == "explicit" else args.pugc
                metrics, pair = run_workflow(executable, directory, meshes, base, composed=name == "compose")
                pairs.append(pair)
                results[name].append(metrics)
            assert pairs[0] == pairs[1], "Published maps or receipts differ"
        print(json.dumps({name: {key: median(row[key] for row in rows) for key in rows[0]}
                          for name, rows in results.items()}, indent=2))


if __name__ == "__main__":
    main()
