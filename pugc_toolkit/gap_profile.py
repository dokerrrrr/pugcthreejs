"""Safe late-QA handoff from authored routes/receipts. Never infer intent from a final pose."""

import json
from hashlib import sha256
from pathlib import Path

import numpy as np

from . import cli_protocol as cli
from .gap_play_area import PlayArea
from .ugc_project import read_saved_pair


def _resource(code, message, action):
    return cli.CliError(cli.RESOURCE, code, message, action)


def file_json(path):
    p = Path(path)
    if p.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("QA input exceeds 8 MiB")
    value = json.loads(p.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def discover(path, supplied):
    if supplied:
        return Path(supplied)
    p = Path(path).with_suffix(".checks.json")
    return p if p.is_file() else None


def simplify_spans(points, tolerance=20.0):
    """Volume envelopes only: retain actual route samples for walk witness tests."""
    if len(points) < 3:
        return points
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a <= 1:
            continue
        origin = points[a]
        v = points[b] - origin
        t = np.clip((points[a + 1 : b] - origin) @ v / max(v @ v, 1e-20), 0, 1)
        error = np.linalg.norm(points[a + 1 : b] - origin - t[:, None] * v, axis=1)
        j = int(np.argmax(error))
        if error[j] > tolerance:
            k = a + 1 + j
            keep.add(k)
            stack.extend([(a, k), (k, b)])
    return points[sorted(keep)]


def checks_profile(
    path,
    checks,
    receipt=None,
    *,
    radius_cm=850.0,
    primary_assemblies=(),
    baseline=None,
    base_receipt=None,
):
    """Convert EXISTING authored walkable_route checks to a conservative route neighbourhood.
    This is not a whole-map playable boundary; every seed still needs native physical evidence.
    A single author's assembly selection applies to all its placements, not individual seams.
    """
    if not np.isfinite(radius_cm) or not 150.0 <= radius_cm <= 1300.0:
        raise ValueError("route radius must be 150–1300 cm")
    raw, meta, ident = read_saved_pair(path, receipt)
    cp = discover(path, checks)
    if cp is None:
        raise _resource(
            "playable_inputs_missing",
            "No playable profile or authored route checks found. No map has been scanned.",
            "Supply MAP.play.json or --checks existing route-checks.json. A bare map does not establish intended gameplay.",
        )
    obj = file_json(cp)
    if obj.get("pugc_sha256") and obj["pugc_sha256"] != ident["pugc_sha256"]:
        raise ValueError("Authored checks are pinned to a different revision")
    if obj.get("schema") != 1 or not isinstance(obj.get("checks"), list):
        raise ValueError("Expected toolkit schema-1 checks document")
    routes = []
    volumes = []
    seen = set()
    terrain = False
    for item in obj["checks"]:
        if item.get("type") != "walkable_route":
            continue
        points = np.array(item["points_cm"], float)
        if (
            points.ndim != 2
            or points.shape[1] != 3
            or not len(points)
            or not np.isfinite(points).all()
        ):
            raise ValueError("Invalid authored route")
        key = tuple(map(tuple, points.round(3)))
        if key in seen or key[::-1] in seen:
            continue
        seen.add(key)
        name = item["id"]
        routes.append({"name": name, "feet_cm": points.tolist()})
        terrain |= bool(item.get("terrain", False))
        # Route neighbourhood is a continuous capsule-like per-span volume. Do not bridge
        # distant floors/arms with one giant bounds box. Preserve each span's 3D band.
        points = simplify_spans(points)
        for j, (a, b) in enumerate(
            zip(points, points[1:]) if len(points) > 1 else [(points[0], points[0])]
        ):
            diff = b[:2] - a[:2]
            L = np.linalg.norm(diff)
            u = diff / L if L > 1e-8 else np.array([1.0, 0])
            v = np.array([-u[1], u[0]])
            # Inflate ends as well so a legitimate seam beside a turn remains measurable.
            r = radius_cm
            A = a[:2] - u * r
            B = b[:2] + u * r
            xy = np.array([A - v * r, B - v * r, B + v * r, A + v * r])
            volumes.append(
                dict(
                    name=f"{name}:{j}",
                    xy_cm=xy.tolist(),
                    z_cm=[float(min(a[2], b[2]) - 75), float(max(a[2], b[2]) + 320)],
                )
            )
    if not routes:
        raise _resource(
            "no_walkable_route",
            "No authored walkable_route in the checks.",
            "Use an explicit play-area file with route seeds, or add the actual intended routes.",
        )
    if len(volumes) > 2048:
        raise ValueError(
            "More than 2048 route neighbourhood spans. Simplify the route document or provide explicit gameplay volumes."
        )
    profile = dict(
        schema="pugc-play-area/1",
        units="game-xyz-cm",
        pugc_sha256=ident["pugc_sha256"],
        scope_kind="authored_route_neighbourhood",
        provenance={
            "checks_sha256": sha256(cp.read_bytes()).hexdigest(),
            "map_receipt_sha256": ident.get("receipt_sha256"),
            "radius_cm": radius_cm,
            "terrain_requested": terrain,
        },
        volumes=volumes,
        routes=routes,
    )
    if primary_assemblies:
        if not ident.get("receipt_sha256"):
            raise ValueError(
                "Primary assembly selection requires a pinned companion receipt"
            )
        permitted = set(primary_assemblies)
        names = {i.get("assembly") for i in meta["instances"]}
        if permitted - names:
            raise ValueError(
                "Unknown primary assembly names: "
                + ", ".join(sorted(permitted - names))
            )
        primary = [
            i for i, r in enumerate(meta["instances"]) if r.get("assembly") in permitted
        ]
        profile["intent"] = dict(
            primary_indices=primary, author_approved_assemblies=sorted(permitted)
        )
    if baseline:
        if not profile.get("intent"):
            raise ValueError(
                "Approved baseline requires explicitly designated primary assemblies"
            )
        br, bm, bi = read_saved_pair(baseline, base_receipt)
        if not bi.get("receipt_sha256"):
            raise ValueError("Approved baseline requires a pinned companion receipt")
        if bi["pugc_sha256"] == ident["pugc_sha256"]:
            raise ValueError(
                "Baseline and current have identical bytes: select a previously approved independent revision, not this map"
            )
        profile["intent"]["approved_baseline"] = {
            "pugc_sha256": bi["pugc_sha256"],
            "receipt_sha256": bi["receipt_sha256"],
            "primary_assemblies": sorted(permitted),
        }
    p = PlayArea(profile)
    p.source_sha256 = sha256(
        json.dumps(
            profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    p.map_hash = ident["pugc_sha256"]
    return p
