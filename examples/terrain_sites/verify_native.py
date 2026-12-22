from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess

from argparse import ArgumentParser

parser = ArgumentParser(description="Replay the terrain sites acceptance through a public pugc CLI.")
parser.add_argument("--cli", type=Path, required=True)
parser.add_argument("--base-level", type=Path, required=True)
parser.add_argument("--meshes", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True, help="New output directory")
args = parser.parse_args()
cli, island, meshes, out = (v.resolve() for v in (args.cli, args.base_level, args.meshes, args.out))
out.mkdir()
(out / "request.json").write_bytes(Path(__file__).with_name("pavilion.json").read_bytes())

def run(*args, status=0):
    p = subprocess.run([str(cli), "--json", *map(str, args)],
                       cwd=out, env={k:v for k,v in os.environ.items() if k != "PYTHONPATH"}, capture_output=True, check=False)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    return json.loads(p.stdout)

def write(name, value):
    (out / name).write_text(json.dumps(value, indent=2))

base = run("init", "source.json", "--name", "Site transfer")["data"]["project_sha256"]
initial = run("area", 52000, 49500, 58000, 53000, "--sites", "request.json", "--sites-report", "native-report.json",
              "--out", "native-sites.png", "--base-level", island)
repeated = run("area", 52000, 49500, 58000, 53000, "--sites", "request.json", "--sites-report", "native-report-2.json",
               "--base-level", island)
assert initial["data"] == repeated["data"]
report_path = out / "native-report.json"
report = json.loads(report_path.read_bytes())
digest = sha256(report_path.read_bytes()).hexdigest()
assert digest == initial["data"]["report_sha256"]
for bounds, relief in [([52028,49726,52628,50126],5.6875),([55591,51901,56191,52301],201.2890625)]:
    assert run("area", *bounds, "--base-level", island)["data"]["height_range_cm"] == relief

parts = [{"id":"left","fields":{"objectId":13001,"at_cm":[-50,-90,0],"scale":[.10,.10,.25]}},
         {"id":"right","fields":{"objectId":13001,"at_cm":[-50,190,0],"scale":[.10,.10,.25]}}]
measured = {}
for site in report["options"]:
    label = site["id"]
    measured[label] = run("area", *site["bounds_cm"], "--base-level", island)["data"]["height_range_cm"]
    assert measured[label] == site["relief_cm"] and site["edges_covered"]
    if label not in ("A","B"):
        continue
    fragment = run("site-frame", "native-report.json", label, "--expect-report-sha256", digest,
                   "--assembly", "posts", "--id", "gate", "--base-level", island)["data"]
    op = fragment["place_assembly"]
    write(f"{label}-recipe.json", {"schema":1,"base_sha256":base,"assemblies":{"posts":parts},"operations":[op]})
    run("compose", "source.json", f"{label}-recipe.json", "--out", f"{label}.pugc")
    x,y,z = op["at_cm"]
    yaw = math.radians(op["yaw_deg"])
    point = lambda dist: [x + dist * math.cos(yaw), y + dist * math.sin(yaw), z]
    checks = [{"id":"support-"+side,"type":"footprint_support","instance":f"gate/{side}",
               "samples":5,"tolerance_cm":14} for side in ("left","right")]
    checks.append({"id":"entry-from-outside","type":"walkable_route","points_cm":[point(-410),point(200)],
                   "width_cm":90,"height_cm":175,"max_step_cm":12,"max_slope_deg":20,"terrain":True})
    write(f"{label}-checks.json", {"schema":1,"checks":checks})
    v = subprocess.run([str(cli), "--json", "verify", f"{label}.pugc",
                        f"{label}-checks.json","--meshes",str(meshes),"--base-level",str(island)],
                       cwd=out, env={k:v for k,v in os.environ.items() if k != "PYTHONPATH"}, capture_output=True, check=False)
    assert v.returncode == 0, (label, v.stdout, v.stderr)
    output = json.loads(v.stdout)
    (out / f"{label}-verified.json").write_bytes(v.stdout)
    measured[label] = {"relief_cm": measured[label], "sha256": output["data"].get("pugc_sha256"),
                       "checks": [(check["id"],check["status"], len(check.get("issues",[]))) for check in output["data"]["checks"]]}
    print(label, v.returncode, measured[label], flush=True)

# Place an actual static mesh across A's volume, and require the resulting option set not to reuse that location.
value = report["options"][0]
x, y, z = value["origin_cm"]
run("place", "source.json", "known-obstacle", 12005, "--at-cm", x, y, z, "--assembly", "Existing")
occupied_hash = sha256((out/"source.json").read_bytes()).hexdigest()
request = json.loads((out/"request.json").read_bytes())
write("map-request.json", {**request, "clearance_cm": 230})
mapped = run("area", 52000, 49500, 58000, 53000, "--sites", "map-request.json",
             "--sites-report", "map-report.json", "--map", "source.json", "--meshes", meshes,
             "--base-level", island)
map_data = json.loads((out/"map-report.json").read_bytes())
assert map_data["project_sha256"] == occupied_hash
assert map_data["rejections"]["static_obstruction"] > 0
assert map_data["closest_rejected"]["static_obstruction"]["blocking_placements"] == ["known-obstacle"]
assert all(o["center_xy_cm"] != value["center_xy_cm"] for o in map_data["options"])
assert all(o["clearance"] == "no_static_mesh_in_prism" for o in map_data["options"])
write("native-measured.json", {"measured": measured, "search_stdout_bytes": len(json.dumps(initial, separators=(",",":")).encode()),
                               "report_sha256": digest, "island_sha256": report["base_level_sha256"],
                               "map_static_rejections": map_data["rejections"]["static_obstruction"]})
