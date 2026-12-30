"""Original static industrial fan. No external geometry. Compare two authored blade sets."""

import argparse
import json
from math import radians, sin, cos
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.spatial.transform import Rotation

from pugc_toolkit.authoring import Recipe
from pugc_toolkit.prop_atlas import card
from pugc_toolkit.resources import MESHES, TEXTURES


def cli(*args):
    result = subprocess.run(
        [sys.executable, "-m", "pugc_toolkit", "--json", *map(str, args)], capture_output=True, text=True
    )
    if result.returncode:
        raise ValueError(result.stderr or result.stdout)
    return json.loads(result.stdout)["data"]


def fan(revision, variant):
    recipe = Recipe(revision)
    origin = np.array([50000.0, 51000.0, 2000.0])
    vertical = Rotation.from_euler("x", 90, degrees=True)

    def put(key, oid, delta, scale, rot=Rotation.identity()):
        # Centre the entire scaled mesh, even with a corner or offset native pivot.
        local_mid = np.mean(card(oid, scale)["bounds_cm"], axis=0)
        at = origin + np.asarray(delta) - rot.apply(local_mid)
        recipe.native(
            {
                "op": "add",
                "id": key,
                "fields": {
                    "objectId": oid,
                    "at_cm": at.round(4).tolist(),
                    "assembly": "Ventilation",
                    "rotation_xyzw": rot.as_quat().tolist(),
                    "scale": list(scale),
                },
            }
        )

    # These choices are independent from the order returned by atlas parts.
    put("base", 13003, (0, 0, -249), (1.52, 1.92, 3.1), Rotation.from_euler("z", 90, degrees=True))
    for sign, key in [(-1, "left"), (1, "right")]:
        put("foot-" + key, 12005, (sign * 154, 0, -189), (1.13, 1.74, 0.34))
    put("ring", 16087, (0, 0, 0), (3.3, 4.6, 4.57), Rotation.from_euler("z", 90, degrees=True))
    # First trial exposes a large barrel lid. The open trial replaces it with two rear braces.
    if variant == "boards":
        put("shroud", 16037, (0, 37, 0), (4.44, 4.44, 0.23), vertical)
    else:
        for i, angle in enumerate((-45, 45)):
            put(
                f"brace-{i}",
                13003,
                (0, 31 + 6 * i, 0),
                (0.10, 1.08, 1.0),
                Rotation.from_euler("y", angle, degrees=True) * vertical,
            )
        vertical = Rotation.from_euler("x", -90, degrees=True)
    put("motor", 16038, (0, -8, 0), (1.18, 1.18, 0.68), vertical)
    put("axle", 16037, (0, -50, 0), (0.61, 0.61, 0.14), vertical)
    count = 6 if variant == "boards" else 9
    for i in range(count):
        angle = 360 * i / count
        axis = Rotation.from_euler("y", angle, degrees=True)
        center = [92 * sin(radians(angle)), -10, 92 * cos(radians(angle))]
        blade = (
            axis
            * Rotation.from_euler("y", 18, degrees=True)
            * vertical
            * Rotation.from_euler("y", 32, degrees=True)
        )
        if variant == "boards":
            put(
                f"blade-{i}",
                12067,
                center,
                (2.0, 0.49, 0.59),
                axis * Rotation.from_euler("z", 28, degrees=True),
            )
        else:
            put(f"blade-{i}", 13003, center, (0.32, 0.37, 1.12), blade)
    return recipe.to_json()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("--chromium")
    p.add_argument("--no-render", action="store_true")
    args = p.parse_args()
    args.work.mkdir(parents=True)
    base = args.work / "base.json"
    project = cli("init", base, "--name", "Ventilation")
    for variant in ("boards", "plates"):
        recipe = args.work / (variant + ".json")
        recipe.write_text(fan(project["project_sha256"], variant), encoding="utf8")
        binary = args.work / (variant + ".pugc")
        out = cli("compose", base, recipe, "--meshes", MESHES, "--out", binary)
        cli("validate", binary)
        print(variant, out["pugc_sha256"], flush=True)
        if not args.no_render:
            for name, eye in [("front", [50000, 50060, 2000]), ("angle", [50485, 50120, 2200])]:
                opts = ["--chromium", args.chromium] if args.chromium else []
                cli(
                    "preview",
                    binary,
                    "--out",
                    args.work / f"{variant}-{name}.png",
                    "--no-island",
                    "--mode",
                    "textured",
                    "--style",
                    "presentation",
                    "--size",
                    960,
                    720,
                    "--eye-cm",
                    *eye,
                    "--target-cm",
                    50000,
                    51000,
                    1980,
                    "--fov-deg",
                    38 if name == "front" else 43,
                    "--meshes",
                    MESHES,
                    "--textures",
                    TEXTURES,
                    "--offline",
                    *opts,
                )


if __name__ == "__main__":
    main()
