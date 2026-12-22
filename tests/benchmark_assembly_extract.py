"""Compare ordinary hand-authored definitions, local Python, and saved selections."""
import argparse
from hashlib import sha256
from inspect import getsource
from math import isclose
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import tiktoken

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pugc_toolkit.ugc_project import raw_with_receipt  # noqa: E402

ENC = tiktoken.get_encoding("o200k_base")


def explicit_python(source, origin):
    """Strong prepared native generator. Uses only the existing project JSON and native grammar."""
    parts = []
    for row in source["instances"]:
        if row["assembly"] != "Gate":
            continue
        pose = row["spawnTransform"]
        parts.append({"id": row["id"], "fields": {"objectId": row["objectId"], "zone": row["zone"],
            "at_cm": [float(pose["translation"][axis] - d) for axis, d in zip("xyz", origin)],
            "rotation_xyzw": [float(pose["rotation"][axis]) for axis in "xyzw"],
            "scale": [pose["scale3D"][axis] for axis in "xyz"], "role": row["role"]}})
    return {"bay": parts}


def tokens(text):
    return len(ENC.encode(text))


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def equivalent(paths):
    decoded = [raw_with_receipt(path) for path in paths]
    first, receipt = decoded[0]
    for raw, other in decoded[1:]:
        assert {key: value for key, value in receipt.items() if key != "pugc_sha256"} == {
            key: value for key, value in other.items() if key != "pugc_sha256"}
        assert {k: v for k, v in raw.items() if k != "objects"} == {k: v for k, v in first.items() if k != "objects"}
        for a, b in zip(first["objects"], raw["objects"], strict=True):
            assert {k: v for k, v in a.items() if k != "spawnTransform"} == {
                k: v for k, v in b.items() if k != "spawnTransform"}
            a, b = a["spawnTransform"], b["spawnTransform"]
            for field in ("translation", "scale3D"):
                assert all(isclose(a[field][axis], b[field][axis], abs_tol=1e-9) for axis in "xyz")
            assert any(all(isclose(a["rotation"][axis], sign * b["rotation"][axis], abs_tol=1e-12)
                           for axis in "xyzw") for sign in (1,-1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", type=Path, help="Use the independently installed console entrypoint.")
    args = parser.parse_args()
    command = [str(args.pugc.resolve())] if args.pugc else [sys.executable, "-B", "-m", "pugc_toolkit"]
    environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if not args.pugc:
        environment["PYTHONPATH"] = str(ROOT)

    rows = []
    with TemporaryDirectory() as temp:
        work = Path(temp)

        def run(*argv, req=None, mode="--agent"):
            data = "" if req is None else compact(req)
            begin = perf_counter()
            p = subprocess.run([*command, mode, *map(str, argv)], cwd=work, env=environment, check=True,
                               input=data, capture_output=True, encoding="utf-8", timeout=60)
            return json.loads(p.stdout), [tokens(data), tokens(p.stdout), round(perf_counter() - begin, 4)]

        revision = run("init", "base.json", "--name", "Original assembly")[0]["data"]["project_sha256"]
        clean = run("init", "clean.json", "--name", "Copy destination")[0]["data"]["project_sha256"]

        for n in (2, 100):
            source = f"source-{n}.json"
            name = f"N{n}"
            origin = [50000, 51000, 1200]
            operations = [{"op": "add", "id": f"p-{i}", "fields": {"objectId": 12005, "assembly": "Gate",
                           "at_cm": [50000 + 80 * i + i % 5, 51000 + (i % 3) * 17, 1200 + (i % 4) * 23],
                           "role": "beam" if i % 3 == 0 else "post", "scale": [1 + (i % 3) * .2, 1, 1],
                           "yaw_deg": i % 9 * 7}}
                          for i in range(n)]
            run("compose", "base.json", "-", "--out", name + ".pugc",
                req={"schema": 1, "base_sha256": revision, "operations": operations})
            run("import", name + ".pugc", source)
            q = operations[0]["fields"]["at_cm"]
            expected = [52000 - (q[1] - origin[1]), 52000 + q[0] - origin[0], 1300 + q[2] - origin[2]]
            request = {"schema": 1, "base_sha256": clean,
                       "operations": [{"op": "place_assembly", "id": "copy", "assembly": "bay",
                                       "at_cm": [52000, 52000, 1300], "yaw_deg": 90}],
                       "checks": [{"id": "position", "type": "position", "instance": "copy/p-0",
                                   "expected_cm": expected, "tolerance_cm": .000001}]}
            checks = work / f"checks-{n}.json"
            checks.write_text(compact({"schema": 1, "checks": request["checks"]}), encoding="utf8")

            info, inspect = run("inspect", source, "--assembly", "Gate", "--list", "--limit", 100)
            table = info["data"]
            skipped = {tuple(pair) for pair in table.get("missing", ())}
            observed = [{**table["shared"], **{key: entry[j] for j, key in enumerate(table["columns"])
                                               if (i, j) not in skipped}}
                        for i, entry in enumerate(table["rows"])]
            # The manually transcribed JSON baseline uses only the compact public page.
            hand = [{"id": row["id"], "fields": {"objectId": row["objectId"], "zone": row["zone"],
                    "at_cm": [value - d for value, d in zip(row["at_cm"], origin, strict=True)],
                    "rotation_xyzw": row["rotation_xyzw"], "scale": row["scale"], "role": row["role"]}}
                    for row in observed]
            begin = perf_counter()
            generated = explicit_python(json.loads((work / source).read_bytes()), origin)
            gen_s = perf_counter() - begin
            template = work / f"bay-{n}.json"
            exported, extract = run("inspect", source, "--assembly", "Gate", "--save-assembly", template, "--name",
                                    "bay", "--origin-cm", *origin, "--yaw-deg", 0)
            assert exported["data"]["parts"] == n and extract[1] <= 350
            pairs, paths, cases = [], [], {}
            for variant, payload, include in (
                ("manual", {**request, "assemblies": {"bay": hand}}, ()),
                ("python", {**request, "assemblies": generated}, ()),
                ("saved", request, ("--include-assembly", template)),
            ):
                target = f"{variant}-{n}.pugc"
                built, compose = run("compose", "clean.json", "-", "--out", target, *include, req=payload)
                verified, verify = run("verify", target, checks)
                assert verified["data"]["pugc_sha256"] == built["data"]["pugc_sha256"]
                assert verified["data"]["check_status"] == {"pass": 1}
                paths.append(work / target)
                pairs.append(((work / target).read_bytes(), (work / (target + ".json")).read_bytes()))
                initial = [inspect] if variant == "manual" else [extract] if variant == "saved" else []
                totals = [*initial, compose, verify]
                cases[variant] = {"compose_input": compose[0], "cli_calls": len(totals),
                                  "stdin_total": sum(row[0] for row in totals),
                                  "stdout_total": sum(row[1] for row in totals),
                                  "seconds": round(sum(row[2] for row in totals) + (gen_s if variant == "python" else 0), 4)}
            equivalent(paths)
            rows.append({"parts": n, "cases": cases, "export_stdout_tokens": extract[1],
                         "template_bytes": template.stat().st_size,
                         "map_bytes_equal": pairs[0][0] == pairs[1][0] == pairs[2][0],
                         "receipt_bytes_equal": pairs[0][1] == pairs[1][1] == pairs[2][1],
                         "python_and_saved_bytes_equal": pairs[1] == pairs[2],
                         "map_sha256": [sha256(pair[0]).hexdigest() for pair in pairs]})
    print(json.dumps({"prepared_python_source_tokens": tokens(getsource(explicit_python)), "runs": rows}, indent=2))


if __name__ == "__main__":
    main()
