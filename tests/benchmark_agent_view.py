"""Transport-only acceptance probe for #19 (not the model evaluation in #18)."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic


def evaluate(new, baseline, meshes, island):
    import tiktoken

    encoding = tiktoken.get_encoding("o200k_base")
    measurements = {}

    def call(exe, cwd, mode, *args, body=None, expected=0, record=None):
        command = [str(exe), mode, *map(str, args)]
        request = "" if body is None else json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        start = monotonic()
        p = subprocess.run(command, cwd=cwd, input=request.encode("utf-8"), capture_output=True, timeout=90)
        result = json.loads(p.stdout)
        assert p.returncode == result["exit_code"] == expected, (command, result, p.stderr)
        if record is not None:
            measurements[record] = {"stdout_tokens": len(encoding.encode_ordinary(p.stdout.decode("utf-8"))),
                                    "stdout_bytes": len(p.stdout), "stdin_tokens": len(encoding.encode_ordinary(request)),
                                    "exit_code": p.returncode, "seconds": round(monotonic() - start, 3)}
        return result["data"]

    def decode_rows(table):
        missing = {tuple(item) for item in table.get("missing", ())}
        return [{**table["shared"], **{key: row[column] for column, key in enumerate(table["columns"])
                                       if (index, column) not in missing}}
                for index, row in enumerate(table["rows"])]

    with TemporaryDirectory(prefix="pugc-19-") as tmp:
        old_cwd, new_cwd = Path(tmp) / "old", Path(tmp) / "new"
        old_cwd.mkdir()
        new_cwd.mkdir()
        versions = {"baseline": call(baseline, old_cwd, "--json", "--version")["version"],
                    "candidate": call(new, new_cwd, "--agent", "--version")["version"]}
        rev = call(baseline, old_cwd, "--json", "init", "base.json", "--name", "Colonnade",
                   record="baseline_init")["project_sha256"]
        call(new, new_cwd, "--agent", "init", "start.json", "--name", "Colonnade", record="candidate_init")
        call(new, new_cwd, "--agent", "capabilities", record="candidate_start")
        call(baseline, old_cwd, "--json", "capabilities", record="baseline_start")
        op = {"op": "array", "id": "post", "fields": {"objectId": 12005, "assembly": "Галерея у воды",
                                                      "role": "опора", "at_cm": [50000, 51000, 1200]},
              "axes": [{"count": 2, "step_cm": [0, 600, 0]}, {"count": 50, "step_cm": [200, 0, 0]}]}
        req = {"schema": 1, "base_sha256": rev, "operations": [op]}
        call(baseline, old_cwd, "--json", "compose", "base.json", "-", "--out", "col.pugc", body=req)
        call(baseline, old_cwd, "--json", "import", "col.pugc", "col.json")
        for name in ("base.json", "col.pugc", "col.pugc.json", "col.json"):
            shutil.copyfile(old_cwd / name, new_cwd / name)

        wall = ("search", "wall", "--limit", "8")
        original = call(baseline, old_cwd, "--json", *wall, "--compact", record="baseline_wall")
        compact = call(new, new_cwd, "--agent", *wall, record="candidate_wall")
        assert [(r["objectId"], r["name"], r["weight"], r["dimensions_source"]) for r in original["results"]] == [
            (r["objectId"], r["name"], r["weight"], r["dimensions_source"]) for r in decode_rows(compact)]

        inspect = ("inspect", "col.json", "--list", "--limit", "20")
        original = call(baseline, old_cwd, "--json", *inspect, record="baseline_inspect")
        compact = call(new, new_cwd, "--agent", *inspect, record="candidate_inspect")
        assert compact["project_sha256"] == original["project_sha256"]
        for new_row, old_row in zip(decode_rows(compact), original["placements"], strict=True):
            assert new_row["id"] == old_row["id"] and new_row["role"] == "опора"
            transform = old_row["spawnTransform"]
            assert new_row["at_cm"] == [transform["translation"][axis] for axis in "xyz"]
            assert new_row["rotation_xyzw"] == [transform["rotation"][axis] for axis in "xyzw"]
            assert new_row["scale"] == [transform["scale3D"][axis] for axis in "xyz"]

        call(baseline, old_cwd, "--json", "schema", "compose", record="baseline_schema")
        focused = call(new, new_cwd, "--agent", "schema", "compose", "--op", "array", record="candidate_schema")
        demo = {**focused["example"], "base_sha256": rev}
        call(new, new_cwd, "--agent", "compose", "base.json", "-", body=demo, record="candidate_schema_apply")

        route = {"id": "walk", "type": "walkable_route", "points_cm": [[50000, 51300, 1064], [59800, 51300, 1064]],
                 "width_cm": 100, "height_cm": 180, "max_step_cm": 12, "terrain": True}
        verify = ("verify", "col.pugc", "-", "--meshes", meshes, "--base-level", island)
        req = {"schema": 1, "checks": [route]}
        old = call(baseline, old_cwd, "--json", *verify, body=req, expected=2, record="baseline_route")["checks"][0]
        assert (len(old["samples"]), len(old["issues"])) == (197, 129), (len(old["samples"]), len(old["issues"]))
        compact = call(new, new_cwd, "--agent", "--full-report", "walk.json", *verify, body=req, expected=2,
                       record="candidate_route")["checks"][0]
        assert compact["ranges"] == [{"leg": 0, "reason": "no_support", "distance_cm": [3400, 9800], "count": 129,
                                      "first_at_cm": [53400, 51300, 1064]}], compact
        views = {}
        for offset in (0, 126, 0):
            p = call(new, new_cwd, "--agent", "report", "walk.json", "--check", "walk", "--offset", offset, "--limit", 3,
                     record=f"candidate_disclosure_{offset}_{len(views)}")
            assert p["rows"] == old["issues"][offset:offset + 3] and p["recorded"] == 129
            views[len(views)] = p

        for name, cwd, exe, mode in (("baseline", old_cwd, baseline, "--json"), ("candidate", new_cwd, new, "--agent")):
            edit = {"schema": 1, "base_sha256": original["project_sha256"], "operations": [
                {"op": "update", "id": "post-0-0", "fields": {"at_cm": [50000, 51100, 1200]}}]}
            call(exe, cwd, mode, "edit", "col.json", "-", "--dry-run", body=edit, record=f"{name}_next_edit")
        inputs = {name: sha256((old_cwd / name).read_bytes()).hexdigest()
                  for name in ("base.json", "col.pugc", "col.pugc.json", "col.json")}
    limits = {"wall": 600, "inspect": 800, "schema": 450, "route": 500, "start": 500}
    budgets = {key: {"limit": limit, "measured": measurements[f"candidate_{key}"]["stdout_tokens"],
                     "pass": measurements[f"candidate_{key}"]["stdout_tokens"] <= limit} for key, limit in limits.items()}
    return {"kind": "CLI transport only", "encoding": "o200k_base", "versions": versions,
            "inputs_sha256": inputs, "measurements": measurements, "budgets": budgets}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--meshes", required=True, type=Path)
    parser.add_argument("--island", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = evaluate(*(path.resolve() for path in (args.pugc, args.baseline, args.meshes, args.island)))
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.write_text(data, encoding="utf-8")
    print(data, end="")
    return 0 if all(probe["pass"] for probe in report["budgets"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
