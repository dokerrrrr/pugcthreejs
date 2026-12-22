"""Trusted gallery generator: run it yourself; pugc receives JSON only."""
import argparse
import json
from pathlib import Path

Z = 1058.59375
HEIGHT = 311.4501
POST = 12088
SLAB = 13001
MODES = (7, 11)


def gallery(add, n):
    """One deterministic author source, shared by both authoring frontends."""
    if type(n) is not int or n not in MODES:
        raise ValueError("Choose 7 or 11 gallery sections.")
    for i in range(n):
        x, y = 38800 + 200 * i, 51000
        w, h = 320 + 40 * (i % 3), 1.10 + .12 * (i % 3)
        add(f"low-{i}", POST, (x, y - w, Z), assembly="gallery", scale=(1, 1, h))
        add(f"high-{i}", POST, (x + 30 * (i == 2), y + w, Z), assembly="gallery", scale=(1, 1, h))
        add(f"slab-{i}", SLAB, (x - 100, y + w + 50, Z + HEIGHT * h), assembly="gallery",
            scale=(.2, (2 * w + 100) / 1000, 1))


def checks_for(operations, n):
    """Native mesh bounds checks: published asset measurements, in game XYZ cm."""
    local = {
        POST: ([-26.559937, -26.559937, 0], [26.560915, 26.56067, HEIGHT]),
        SLAB: ([0, -1000, 0], [1000, 0, 20]),
    }
    checks = []
    for entry in operations:
        key = entry["id"]
        fields = entry["fields"]
        limits = [[x + s * v for x, s, v in zip(fields["at_cm"], fields["scale"], point, strict=True)]
                  for point in local[fields["objectId"]]]
        checks.append({"id": f"bounds-{key}", "type": "bounds", "ids": [key], "expected_cm": limits,
                       "tolerance_cm": .15})
    checks.append({"id": "corridor", "type": "clear_volume", "min_cm": [38700, 50910, Z],
                   "max_cm": [38800 + 200 * (n - 1) + 100, 51090, Z + 210]})
    return checks


def native_recipe(scene, n):
    """Strong baseline: no Toolkit imports; a ready stdlib generator emits native JSON."""
    operations = []

    def add(key, object_id, at_cm, *, assembly, scale):
        operations.append({"op": "add", "id": key, "fields": {"objectId": object_id, "at_cm": list(at_cm),
                                                              "assembly": assembly, "scale": list(scale)}})

    gallery(add, n)
    return json.dumps({"schema": 1, "base_sha256": scene["project_sha256"], "operations": operations,
                       "checks": checks_for(operations, n)}, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")) + "\n"


def helper_recipe(scene, n):
    from pugc_toolkit.authoring import Recipe

    recipe = Recipe.from_scene(scene)
    gallery(recipe.add, n)
    for check in checks_for(json.loads(recipe.to_json())["operations"], n):
        recipe.check(check)
    return recipe.to_json()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path, help="pugc scene-ir read output")
    parser.add_argument("n", type=int, choices=MODES)
    parser.add_argument("--native", action="store_true", help="Use the plain stdlib Python generator")
    args = parser.parse_args()
    scene = json.loads(args.scene.read_bytes())
    print((native_recipe if args.native else helper_recipe)(scene, args.n), end="")


if __name__ == "__main__":
    main()
