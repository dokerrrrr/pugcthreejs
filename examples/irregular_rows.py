"""Emit an ordinary compose recipe for individually chosen placements (stdlib only)."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


def emit(project, rows, assembly):
    revision = sha256(Path(project).read_bytes()).hexdigest()
    operations = [
        {"op": "add", "id": key, "fields": {"assembly": assembly, "objectId": model, "at_cm": point,
                                              "yaw_deg": yaw, "scale": scale}}
        for key, model, point, yaw, scale in rows
    ]
    return {"schema": 1, "base_sha256": revision, "operations": operations}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("rows", type=Path, help="JSON rows: [placement ID, model ID, XYZ cm, yaw degrees, scale XYZ]")
    parser.add_argument("--assembly", default="Двор")
    args = parser.parse_args()
    json.dump(emit(args.project, json.loads(args.rows.read_bytes()), args.assembly), sys.stdout,
              separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    print()
