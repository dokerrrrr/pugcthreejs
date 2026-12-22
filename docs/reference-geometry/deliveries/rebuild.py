#!/usr/bin/env python3
"""Побайтно пересобирает одну демонстрационную пару PUGC из base.json и recipe.json."""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAPS = json.loads((ROOT / "MAPS.json").read_bytes())["maps"]

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=MAPS)
    parser.add_argument("--meshes", type=Path, required=True, help="ugc_meshes_all.zip")
    parser.add_argument("--island", type=Path, help="mod_main_level.glb (для A и A-site)")
    parser.add_argument("--pugc", default="pugc")
    parser.add_argument("--out", type=Path, required=True, help="Новая папка")
    args = parser.parse_args()
    executable = shutil.which(args.pugc)
    if executable is None:
        parser.error(f"Не найден pugc: {args.pugc}")
    entry = MAPS[args.case]
    source = ROOT / args.case
    mesh = args.meshes.resolve(strict=True)
    assets = ["--meshes", mesh]
    if args.case in ("A", "A-site"):
        if args.island is None:
            parser.error("--island нужен для проверок A и A-site")
        assets += ["--base-level", args.island.resolve(strict=True)]
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)

    def run(*parts, stdin=None):
        proc = subprocess.run(
            [executable, "--json", *map(str, parts)], input=stdin, capture_output=True, text=True,
        )
        if proc.returncode:
            raise SystemExit(proc.stdout or proc.stderr)
        return json.loads(proc.stdout)["data"]

    native = out / entry["map"]
    sidecar = out / entry["sidecar"]
    base = source / "base.json"
    recipe = source / "recipe.json"
    run("compose", base, recipe, *assets, "--expect-pugc-sha256", entry["map_sha256"], "--out", native)
    status = run("release-status", native)
    if (digest(native), digest(sidecar), status["pair_sha256"]) != (
        entry["map_sha256"], entry["sidecar_sha256"], entry["pair_sha256"]
    ):
        raise SystemExit("Хеши файлов или пары не совпали с MAPS.json")
    checks = json.loads(recipe.read_bytes())["checks"]
    report = run(
        "verify", native, "-", *assets, "--strict-scale", "--expect-pair-sha256",
        entry["pair_sha256"], stdin=json.dumps({"schema": 1, "checks": checks}),
    )
    if not report["valid"] or len(report["checks"]) != len(checks) or any(
        row["status"] != "pass" for row in report["checks"]
    ):
        raise SystemExit("Не все встроенные проверки рецепта прошли")
    print(json.dumps({
        "map": entry["map"], "pair_sha256": status["pair_sha256"], "byte_identical": True,
        "recipe_checks_passed": len(checks), "pubg_client_verified": False,
    }, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
