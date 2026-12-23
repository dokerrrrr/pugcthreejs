"""Measure the second placement edit with or without a saved candidate."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import tiktoken

ROOT = Path(__file__).resolve().parents[1]
ENC = tiktoken.get_encoding("o200k_base")


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counts", type=int, nargs="+", default=[10, 1000])
    args = parser.parse_args()
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    output = []
    with TemporaryDirectory() as directory:
        def invoke(*argv, request=None, mode="--agent"):
            stdin = "" if request is None else compact(request)
            start = perf_counter()
            call = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", mode, *map(str, argv)], env=env,
                                  cwd=directory, input=stdin, capture_output=True, encoding="utf-8",
                                  check=True, timeout=90)
            stats = {"in_tokens": len(ENC.encode(stdin)), "out_tokens": len(ENC.encode(call.stdout)),
                     "seconds": round(perf_counter() - start, 4)}
            return json.loads(call.stdout), stats

        base, _ = invoke("init", "base.json", "--name", "Revision cost")
        for n in args.counts:
            request = {"schema": 1, "base_sha256": base["data"]["project_sha256"], "operations": [
                {"op": "add", "id": f"post-{i}", "fields": {
                    "objectId": 12005, "assembly": "Fence", "at_cm": [100 + i % 50 * 200, 100 + i // 50 * 200, 20]}}
                for i in range(n)]}
            parent = f"a{n}"
            out = f"b{n}"
            native = f"old-flow-{n}.pugc"
            invoke("compose", "base.json", "-", "--save-candidate", parent, request=request)
            _summary, resume = invoke("resume", parent)
            moved = {"op": "update", "id": "post-0", "fields": {"at_cm": [130, 100, 20]}}
            patch = {"schema": 1, "append": [moved]}
            revised, revise = invoke("revise", parent, "-", "--save-candidate", out, request=patch)
            direct, replay = invoke("compose", "base.json", "-", "--out", native,
                                    request={**request, "operations": [*request["operations"], moved]}, mode="--json")
            assert revised["data"]["pugc_sha256"] == direct["data"]["pugc_sha256"]
            folder = Path(directory)
            assert (folder / out / "map.pugc").read_bytes() == (folder / native).read_bytes()
            assert (folder / out / "map.pugc.json").read_bytes() == (folder / (native + ".json")).read_bytes()
            conventional_patch = {"schema": 1, "base_sha256": base["data"]["project_sha256"], "operations": [moved]}
            output.append({"placements": n, "resume": resume, "revise": revise,
                           "full_native_replay": replay,
                           "native_batch_edit_request_tokens_without_verify": len(ENC.encode(compact(conventional_patch)))})
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
