"""Compare direct, interactive, and local bounded repair on the same gate."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter

import tiktoken

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_bounded_repairs import RepairsTest  # noqa: E402

ENC = tiktoken.get_encoding("o200k_base")


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="Include release using the completed #20 branch.")
    parser.add_argument("--pugc", type=Path, help="Test the installed console script instead of the checkout.")
    args = parser.parse_args()
    executable = [str(args.pugc.resolve())] if args.pugc else [sys.executable, "-B", "-m", "pugc_toolkit"]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if not args.pugc:
        env["PYTHONPATH"] = str(ROOT)
    test = RepairsTest("test_symmetric_boundary_guarded_choice_and_unchanged_parent")
    test.setUp()
    samples = {}

    def invoke(section, *command, data=None, code=0):
        given = "" if data is None else compact(data)
        start = perf_counter()
        process = subprocess.run([*executable, "--agent", *map(str, command)], input=given,
                                 capture_output=True, encoding="utf-8", timeout=90,
                                 cwd=test.work, env=env)
        elapsed = perf_counter() - start
        allowed = code if isinstance(code, tuple) else (code,)
        if process.returncode not in allowed:
            raise RuntimeError((command, process.stdout, process.stderr))
        result = json.loads(process.stdout)
        samples[section].append((len(ENC.encode(given)), len(ENC.encode(process.stdout)), elapsed))
        return result

    def finish(mode, patch):
        child = mode + "-fixed"
        if isinstance(patch, str):
            result = invoke(mode, "revise", "blocked", patch, "--save-candidate", child)
        else:
            result = invoke(mode, "revise", "blocked", "-", "--save-candidate", child, data=patch)
        map_path = f"{child}/map.pugc"
        if args.publish:
            map_path = f"{child}.pugc"
            released = invoke(mode, "publish", child, "--out", map_path)
            assert released["data"]["pugc_sha256"] == result["data"]["pugc_sha256"]
        result2 = invoke(mode, "verify", map_path, f"{child}/checks.json", "--meshes", test.meshes)
        assert result2["data"]["pugc_sha256"] == result["data"]["pugc_sha256"]
        assert result2["data"]["check_status"] == {"pass": 2}
        return (test.work / map_path).read_bytes(), (test.work / (map_path + ".json")).read_bytes()

    def op(distance):
        return {"op": "update", "id": "blocker", "fields": {"at_cm": [50350, 51000 + distance, 1200]}}

    try:
        samples["setup"] = []
        recipe = test.fixture()
        invoke("setup", "compose", "base.json", "-", "--save-candidate", "blocked", "--meshes", test.meshes,
               data=recipe, code=2)
        samples["known"] = []
        fixed = finish("known", {"schema": 1, "append": [op(150)], "only": ["blocker"]})
        samples["bounded"] = []
        goal = {"schema": 1, "check": "gate-center", "move": ["blocker"], "axes": ["+Y", "-Y"],
                "max_cm": 200, "step_cm": 10, "limit": 2}
        found = invoke("bounded", "revise", "blocked", "-", "--suggest", "choices", data=goal)
        assert [(row["axis"], row["delta_cm"]) for row in found["data"]["choices"]] == [
            ("+Y", [0, 150, 0]), ("-Y", [0, -150, 0])]
        assert finish("bounded", "choices/plus-y.json") == fixed

        samples["manual"] = []
        matched = []
        for sign in (1, -1):
            for distance in range(10, 201, 10):
                trial = deepcopy(recipe)
                trial["operations"].append(op(distance * sign))
                result = invoke("manual", "compose", "base.json", "-", "--meshes", test.meshes,
                                data=trial, code=(0, 2))
                if result["exit_code"] == 0:
                    matched.append(distance * sign)
                    break
        assert matched == [150, -150]
        assert finish("manual", {"schema": 1, "append": [op(matched[0])], "only": ["blocker"]}) == fixed
        benchmark = {name: {"cli_calls": len(rows), "stdin_tokens": sum(row[0] for row in rows),
                            "stdout_tokens": sum(row[1] for row in rows),
                            "wall_seconds": round(sum(row[2] for row in rows), 3)}
                     for name, rows in samples.items()}
        assert samples["bounded"][0][1] <= 350
        benchmark["bounded_search"] = {"stdout_tokens": samples["bounded"][0][1], **found["data"]}
        print(json.dumps(benchmark, indent=2))
    finally:
        test.doCleanups()


if __name__ == "__main__":
    main()
