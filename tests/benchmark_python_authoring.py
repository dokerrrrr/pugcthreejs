"""Matched full-cycle test for issue #36. Uses trusted fixtures and local meshes only."""
import argparse
from hashlib import sha256
from inspect import getsource
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import tiktoken

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from examples.python_authoring.gallery import gallery, helper_recipe, native_recipe  # noqa: E402

ENCODING = tiktoken.get_encoding("o200k_base")


def tokens(text):
    return len(ENCODING.encode(text))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--meshes", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("Choose positive --repeats.")
    mesh = args.meshes.resolve(strict=True)
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    python = [sys.executable, "-B"]
    cli = [*python, "-m", "pugc_toolkit", "--json"]
    author = [*python, ROOT / "examples/python_authoring/gallery.py"]
    evidence = {}
    with TemporaryDirectory(prefix="gallery-36-") as directory:
        parent = Path(directory)
        base = parent / "base.json"
        scene = parent / "scene.json"

        def execute(command, *args, text=None, directory=parent):
            proc = subprocess.run([*command, *map(str, args)], cwd=directory, env=env, input=text,
                                  encoding="utf-8", capture_output=True, check=True, timeout=90)
            return proc.stdout

        start = perf_counter()
        execute(cli, "init", base, "--name", "Trusted gallery")
        execute(cli, "scene-ir", "read", base, "--out", scene)
        setup = perf_counter() - start

        def cycle(mode, repeats, n):
            work = parent / f"{mode}-{repeats}-{n}"
            work.mkdir()
            flags = ["--native"] if mode == "native" else []
            start = perf_counter()
            request = execute(author, scene, n, *flags, directory=work)
            generated = perf_counter()
            checks = {"schema": 1, "checks": json.loads(request)["checks"]}
            checks_path = work / "checks.json"
            checks_path.write_text(json.dumps(checks, separators=(",", ":")), encoding="utf-8")
            preview = execute(cli, "compose", base, "-", "--meshes", mesh, text=request, directory=work)
            expected = json.loads(preview)["data"]["pugc_sha256"]
            out = work / f"gallery-{n}.pugc"
            published = execute(cli, "compose", base, "-", "--meshes", mesh, "--out", out,
                                "--expect-pugc-sha256", expected, text=request, directory=work)
            verified = execute(cli, "verify", out, checks_path, "--meshes", mesh, directory=work)
            elapsed = perf_counter() - start
            result = json.loads(verified)["data"]
            assert all(check["status"] == "pass" for check in result["checks"])
            assert result["pugc_sha256"] == expected
            assert json.loads(published)["data"]["pugc_sha256"] == expected
            return {"generation_seconds": generated - start, "cycle_seconds": elapsed,
                    "stdin_recipe_tokens_twice": 2 * tokens(request),
                    "recipe_bytes": len(request.encode()), "recipe_tokens": tokens(request),
                    "checks_file_tokens": tokens(checks_path.read_text()),
                    "backend_stdout_tokens": sum(map(tokens, (preview, published, verified))),
                    "map_sha256": expected,
                    "receipt_sha256": sha256(out.with_suffix(".pugc.json").read_bytes()).hexdigest()}

        for repeat in range(args.repeats):
            order = ("native", "helper") if repeat % 2 == 0 else ("helper", "native")
            for mode in order:
                for n in (7, 11):
                    evidence.setdefault((mode, n), []).append(cycle(mode, repeat, n))

        for n in (7, 11):
            rows = evidence["native", n] + evidence["helper", n]
            assert len({(row["map_sha256"], row["receipt_sha256"]) for row in rows}) == 1

    summary = {"common_authored_gallery_tokens": tokens(getsource(gallery)),
               "ready_frontend_source_tokens": {"native": tokens(getsource(native_recipe)),
                                                "helper": tokens(getsource(helper_recipe))},
               "init_and_scene_seconds_shared": setup,
               "runs": [{"mode": mode, "sections": n,
                         "median_gen_seconds": median(row["generation_seconds"] for row in rows),
                         "median_cycle_seconds": median(row["cycle_seconds"] for row in rows),
                         "evidence_first": rows[0]} for (mode, n), rows in evidence.items()]}
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
