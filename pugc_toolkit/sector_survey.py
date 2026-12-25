"""Derive a whole-map survey from explicitly authorized navigation/annotation.

The NAV reader implements only the CS:GO 16/subversion 1 record layout:
Source navigation format facts (Valve Developer Community NAV and public
format documentation) and CS:GO's trailing per-area 14-byte records.
No proprietary game fixtures, model geometry, tactical metadata or automatic
inference of playable roofs are included. Source size is identity evidence,
not a cryptographic authentication of the NAV's relationship to a BSP.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import stat
import struct

from . import refscene
from .ugc_storage import atomic_write, lock_outputs, output_paths

SCHEMA = "pugc.sector-survey/1"
MAX_INPUT = 64 * 1024 * 1024
MAX_POLYS = 100_000
MAX_LANDMARKS = 10_000
MAX_LINKS = 1_000_000
MAX_COORD = 1e10
MAX_JSON = 32 * 1024 * 1024


def _regular_bytes(path, limit):
    path = Path(path)
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Survey input must be an explicit regular file.")
    with path.open("rb") as fp:
        raw = fp.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("Survey input empty or exceeds its size budget.")
    return raw


class _Reader:
    def __init__(self, data):
        self.raw = data
        self.pos = 0

    def take(self, n):
        if n < 0 or n > len(self.raw) - self.pos:
            raise ValueError("Truncated/unsupported CS:GO NAV record.")
        start = self.pos
        self.pos += n
        return self.raw[start:self.pos]

    def skip(self, n):
        if n < 0 or self.pos + n > len(self.raw):
            raise ValueError("Truncated/unsupported CS:GO NAV record.")
        self.pos += n

    def unpack(self, fmt):
        vals = struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))
        return vals[0] if len(vals) == 1 else vals

    def count(self, fmt, maximum):
        n = self.unpack(fmt)
        if n > maximum:
            raise ValueError("NAV record count exceeds the supported layout or size budget.")
        return n

    def boolean(self):
        v = self.unpack("B")
        if v > 1:
            raise ValueError("Unsupported NAV boolean.")
        return bool(v)


def parse_nav16(raw):
    """Validate and read Source-unit NAV geometry only, retaining directed area links."""
    if len(raw) > MAX_INPUT:
        raise ValueError("NAV exceeds 64 MiB limit.")
    rd = _Reader(raw)
    magic, version, sub, bsp_size = rd.unpack("4I")
    if (magic, version, sub) != (0xFEEDFACE, 16, 1):
        raise ValueError("Only CS:GO NAV version 16/subversion 1 is supported.")
    analyzed = rd.boolean()
    places = [None]
    for _ in range(rd.count("H", 8192)):
        name = rd.take(rd.count("H", 1024))
        if not name or name[-1] != 0 or b"\x00" in name[:-1]:
            raise ValueError("Unsupported NAV place string.")
        places.append(name[:-1].decode("utf8"))
    unnamed = rd.boolean()
    areas = []
    ids = set()
    total_links = 0
    for _ in range(rd.count("I", MAX_POLYS)):
        aid, flags = rd.unpack("II")
        if not aid or aid in ids:
            raise ValueError("NAV area IDs must be unique and nonzero.")
        ids.add(aid)
        nwx, nwy, nwz, sex, sey, sez, nez, swz = rd.unpack("8f")
        q = ((nwx, nwy, nwz), (sex, nwy, nez), (sex, sey, sez), (nwx, sey, swz))
        if (not all(math.isfinite(c) and abs(c) <= 1e7 for v in q for c in v)
                or not (nwx < sex and nwy < sey)):
            raise ValueError("Invalid NAV rectangular area geometry.")
        directed = []
        for _direction in range(4):
            count = rd.count("I", MAX_POLYS)
            total_links += count
            if total_links > MAX_LINKS:
                raise ValueError("NAV exceeds the supported aggregate link budget.")
            directed.append([rd.unpack("I") for _ in range(count)])
        # Omit hiding/encounter and unrelated behavioral fields; validate their
        # bounded byte lengths rather than exposing these records.
        rd.skip(rd.count("B", 255) * 17)
        for _ in range(rd.count("I", MAX_POLYS)):
            rd.skip(10)
            rd.skip(rd.count("B", 255) * 5)
        place = rd.unpack("H")
        if place >= len(places):
            raise ValueError("Unknown NAV place index.")
        ladder_links = []
        for _direction in range(2):
            count = rd.count("I", MAX_POLYS)
            total_links += count
            if total_links > MAX_LINKS:
                raise ValueError("NAV exceeds the supported aggregate link budget.")
            ladder_links.append([rd.unpack("I") for _ in range(count)])
        rd.skip(24)
        rd.skip(rd.count("I", MAX_POLYS) * 5)
        rd.skip(4)
        # CS:GO subversion 1 tail: a one-byte count of 14-byte auxiliary records.
        rd.skip(rd.count("B", 255) * 14)
        areas.append({"id": aid, "flags": flags, "place": places[place],
                      "corners": q, "neighbors": sorted({v for d in directed for v in d}),
                      "connections": directed, "ladder_links": ladder_links})
    if not areas:
        raise ValueError("NAV contains no playable rectangles.")
    ladder_ids = set()
    ladder_areas = set()
    for _ in range(rd.count("I", MAX_POLYS)):
        lid = rd.unpack("I")
        # width, top point, bottom point, length, direction, five endpoint area IDs
        width, *vals = rd.unpack("8f")
        direction = rd.unpack("I")
        ends = rd.unpack("5I")
        if (not lid or lid in ladder_ids or direction > 3 or width <= 0 or vals[-1] <= 0
                or not all(math.isfinite(v) and abs(v) <= 1e7 for v in (width, *vals))):
            raise ValueError("Unsupported or invalid NAV ladder geometry.")
        ladder_ids.add(lid)
        ladder_areas.update(v for v in ends if v)
    if rd.pos != len(raw):
        raise ValueError("Unexpected trailing bytes: unsupported NAV layout.")
    if (not ladder_areas <= ids
            or any(not set(a["neighbors"]) <= ids for a in areas)
            or any(v not in ladder_ids for a in areas for links in a["ladder_links"] for v in links)):
        raise ValueError("NAV references unknown area or ladder IDs.")
    return {"version": version, "subversion": sub, "source_bsp_size": bsp_size,
            "sha256": hashlib.sha256(raw).hexdigest(), "analyzed": analyzed,
            "has_unnamed_areas": unnamed, "ladder_count": len(ladder_ids), "areas": areas}


def _finite(value, shape, label):
    np = refscene.numpy()
    try:
        # bools/strings aren't numeric assertions even if NumPy can coerce them.
        if np.asarray(value).dtype.kind not in {"i", "u", "f"}:
            raise ValueError
        a = np.asarray(value, float)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label}: expected finite numeric values.") from None
    if ((shape is not None and a.shape != shape) or not np.isfinite(a).all()
            or (a.size and np.abs(a).max() > MAX_COORD)):
        raise ValueError(f"{label}: invalid shape or nonfinite/out-of-range coordinate.")
    return a


def _nav_game(ref, nav):
    np = refscene.numpy()
    alignment = ref.get("alignment", {})
    # Source NAV is Z up. An imported Source model in another up-axis cannot be
    # assumed to share the NAV's canonical coordinate frame.
    if alignment.get("up") != "Z":
        raise ValueError("NAV requires canonical IR aligned from Source Z-up coordinates.")
    scale, yaw, mirror = (alignment.get(k) for k in ("unit_cm", "yaw_deg", "mirror_x"))
    if (type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0
            or type(yaw) not in (int, float) or not math.isfinite(yaw) or type(mirror) is not bool):
        raise ValueError("Invalid or incomplete canonical IR alignment.")
    orig = _finite(alignment.get("source_origin"), (3,), "reference source origin")
    dest = _finite(alignment.get("origin_cm"), (3,), "reference game origin")
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    mat = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.]])
    mat = mat @ np.diag([-1 if mirror else 1, 1, 1]) * scale
    # Canonical IR's source size is available for VBSP imports, not arbitrary
    # meshes. Do not silently treat size-only correspondence as map identity.
    ev = ref.get("level_evidence") or {}
    recorded = ev.get("io", {}).get("file_bytes") if ev.get("format") == "source1_vbsp21" else None
    if recorded is not None and (type(recorded) is not int or recorded <= 0):
        raise ValueError("Invalid source BSP byte size in reference IR.")
    declared = nav["source_bsp_size"]
    member = ev.get("embedded_nav") or {}
    expected = "maps/" + Path(str(ref.get("source", {}).get("name", ""))).stem.casefold() + ".nav"
    exact = (recorded is not None and member.get("status") == "verified_member_bytes"
             and member.get("member") == expected and member.get("sha256") == nav["sha256"])
    if member.get("status") == "verified_member_bytes" and member.get("member") == expected and not exact:
        raise ValueError("Supplied NAV SHA-256 does not match the exact embedded map NAV.")
    if recorded is not None and declared != recorded and not exact:
        raise ValueError(f"NAV recorded BSP size {declared} does not match reference BSP size {recorded}.")
    data = []
    for area in nav["areas"]:
        corners = np.asarray(area["corners"], float)
        poly = (corners - orig) @ mat.T + dest
        poly = _finite(poly, (4, 3), "transformed NAV corners")
        # Canonical Z-up upward projected winding after mirror.
        if mirror:
            poly = poly[::-1]
        if np.cross(poly[1] - poly[0], poly[2] - poly[0])[2] <= 1e-5:
            raise ValueError("NAV alignment collapsed the projected walk area.")
        data.append((poly, {k: area[k] for k in ("id", "place", "flags", "neighbors", "connections")}))
    return data, {"kind": "csgo_nav16_sub1", "sha256": nav["sha256"], "version": 16, "subversion": 1,
                  "nav_recorded_bsp_bytes": declared, "reference_bsp_bytes": recorded,
                  "source_size_status": ("stale_size_exact_embedded_nav" if declared != recorded else "matched_size_and_embedded_nav") if exact else
                                        "matched_size_only" if recorded is not None else "unknown_no_reference_bsp_size",
                  **({"embedded_nav_member": expected, "embedded_nav_sha256": member["sha256"]} if exact else {}),
                  "nav_analyzed": nav["analyzed"], "ladder_count": nav["ladder_count"],
                  "geometry": "Four original Source NAV corner elevations; non-coplanar quads retain corner data, not a bilinear tessellation."}


def _as_selection(raw):
    if isinstance(raw, dict):
        if set(raw) != {"selections"}:
            raise ValueError("Selection JSON must contain exactly a selections array.")
        raw = raw["selections"]
    if not isinstance(raw, list):
        raise ValueError("Walkable selection must be an array.")
    if len(raw) > MAX_POLYS:
        raise ValueError("Too many walkable selection entries.")
    return raw


def _mesh_game(ref, walkable_parts, selection):
    np = refscene.numpy()
    rows = ref["parts"]
    byid = {p["id"]: p for p in rows}
    if len(byid) != len(rows):
        raise ValueError("Reference IR part IDs are not unique.")
    chosen = {}
    for pid in walkable_parts:
        if not isinstance(pid, str) or pid not in byid or pid in chosen:
            raise ValueError("Unknown or duplicate explicit walkable part.")
        chosen[pid] = None
    for entry in _as_selection(selection):
        if (not isinstance(entry, dict) or set(entry) != {"part", "faces"}
                or not isinstance(entry["part"], str)
                or entry["part"] not in byid
                or entry["part"] in chosen
                or not isinstance(entry["faces"], list) or not 1 <= len(entry["faces"]) <= MAX_POLYS
                or any(type(i) is not int or i < 0 for i in entry["faces"])
                or len(set(entry["faces"])) != len(entry["faces"])):
            raise ValueError("Invalid, duplicate or unknown explicit walkable face selection.")
        chosen[entry["part"]] = sorted(entry["faces"])
    if not chosen:
        raise ValueError("Supply explicit annotated walkable part IDs or triangle selections; ordinary horizontal meshes are not automatically navigable.")
    data = []
    selections = []
    seen = set()
    for part in rows:
        pid = part["id"]
        if pid not in chosen:
            continue
        verts = _finite(part.get("vertices_cm"), None, f"part {pid} vertices")
        faces = np.asarray(part.get("faces"))
        if (verts.ndim != 2 or verts.shape[1] != 3 or not len(verts)
                or faces.ndim != 2 or faces.shape[1] != 3 or not len(faces)
                or faces.dtype.kind not in "iu" or faces.min() < 0 or faces.max() >= len(verts)):
            raise ValueError(f"Invalid canonical geometry for selected part {pid}.")
        indices = range(len(faces)) if chosen[pid] is None else chosen[pid]
        if len(data) + len(indices) > MAX_POLYS:
            raise ValueError("Walkable geometry exceeds the 100,000 polygon budget.")
        if len(indices) and indices[-1] >= len(faces):
            raise ValueError(f"Walkable face index outside part {pid}.")
        selections.append({"part": pid, "all_faces": chosen[pid] is None, "selected_triangles": len(indices)})
        for i in indices:
            poly = verts[faces[i]]
            cross = np.cross(poly[1] - poly[0], poly[2] - poly[0])
            # Explicit selection may use opposing winding, but vertical faces
            # cannot produce a projected floor polygon.
            if abs(cross[2]) <= 1e-5 or abs(cross[2]) <= np.linalg.norm(cross) * 1e-6:
                raise ValueError(f"Explicit walkable face {pid}/{i} has zero projected walk area.")
            if cross[2] < 0:
                poly = poly[::-1]
            key = tuple(sorted(map(tuple, poly.tolist())))
            if key in seen:
                continue
            seen.add(key)
            data.append((poly, {"id": f"{pid}/{i}", "reference_part": pid, "face_index": int(i)}))
    return data, {"kind": "explicit_reference_face_annotation", "selections": selections,
                  "annotation": "Caller asserts these faces are walkable; slope, obstacles, connectivity and clearance are not inferred."}


def _landmark_rows(raw):
    np = refscene.numpy()
    if isinstance(raw, dict):
        if set(raw) != {"landmarks"}:
            raise ValueError("Landmark JSON must contain exactly a landmarks array.")
        raw = raw["landmarks"]
    if not isinstance(raw, list) or len(raw) > MAX_LANDMARKS:
        raise ValueError("Landmarks require an array of up to 10,000 explicitly supported boxes.")
    rows, ids = [], set()
    accepted = {"id", "role", "center_cm", "size_cm", "axes", "material", "evidence", "force", "asset", "confidence"}
    for x in raw:
        if not isinstance(x, dict) or not set(x) <= accepted:
            raise ValueError("Invalid or unsupported landmark fields.")
        name = x.get("id")
        role = x.get("role", "landmark")
        evidence = x.get("evidence")
        force = x.get("force", False)
        material = x.get("material", "unknown")
        if (not isinstance(name, str) or not name.strip() or len(name) > 180 or name in ids
                or role not in ("cover", "landmark", "backdrop")
                or not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 2048
                or not isinstance(material, str) or not material.strip() or len(material) > 240
                or type(force) is not bool):
            raise ValueError("Landmark must have valid unique ID, role, material, explicit evidence and Boolean force.")
        c = _finite(x.get("center_cm"), (3,), "landmark center")
        sz = _finite(x.get("size_cm"), (3,), "landmark size")
        axes = _finite(x.get("axes", np.eye(3)), (3, 3), "landmark axes")
        if (min(sz) <= 0 or max(sz) > 100000
                or not np.allclose(axes @ axes.T, np.eye(3), atol=.001, rtol=0)
                or np.linalg.det(axes) < .999):
            raise ValueError("Landmark must have positive dimensions and proper orthonormal axes.")
        rec = {"id": name, "role": role, "center_cm": c.tolist(), "size_cm": sz.tolist(),
               "axes": axes.tolist(), "material": material, "evidence": evidence, "force": force}
        if "asset" in x:
            if type(x["asset"]) is not int or x["asset"] <= 0:
                raise ValueError("Explicit landmark asset hint must be a positive integer.")
            rec["asset"] = x["asset"]
        if "confidence" in x:
            if not isinstance(x["confidence"], str) or not x["confidence"].strip() or len(x["confidence"]) > 120:
                raise ValueError("Explicit landmark confidence must be nonempty text.")
            rec["confidence"] = x["confidence"]
        ids.add(name)
        rows.append(rec)
    return rows


def build_survey(ref, *, region, region_id="focus", nav=None, walkable_parts=(),
                 selection=(), landmarks=()):
    """Keep full input navigation even when only a small focus region is requested."""
    np = refscene.numpy()
    region = _finite(region, (6,), "region game cm")
    if np.any(region[:3] >= region[3:]):
        raise ValueError("Region requires increasing min and max on every game axis.")
    if not isinstance(region_id, str) or not region_id.strip() or len(region_id) > 180:
        raise ValueError("Region ID must be nonempty text of at most 180 characters.")
    if nav is not None:
        if walkable_parts or selection:
            raise ValueError("Choose NAV or explicit reference face annotation, not both.")
        data, nav_source = _nav_game(ref, nav)
    else:
        data, nav_source = _mesh_game(ref, walkable_parts, list(selection) if isinstance(selection, tuple) else selection)
    if not data:
        raise ValueError("Explicit selection contains no usable walkable polygons.")
    walkable, metadata = [], []
    region_ids = []
    lows, highs = [], []
    for poly, meta in data:
        lo, hi = poly.min(0), poly.max(0)
        overlaps = bool(np.all(hi >= region[:3]) and np.all(lo <= region[3:]))
        if overlaps:
            region_ids.append(meta["id"])
        walkable.append(poly.tolist())
        metadata.append({**meta, "intersects_region_aabb": overlaps})
        lows.append(lo)
        highs.append(hi)
    if not region_ids:
        raise ValueError("Region does not overlap the AABB of any declared playable polygon.")
    lm = _landmark_rows(list(landmarks) if isinstance(landmarks, tuple) else landmarks)
    return {"schema": SCHEMA, "units": "cm", "axis": "game XYZ; Z up",
            "roi_cm": region.tolist(), "whole_play_floor_bounds_cm": [
                *np.min(lows, axis=0).tolist(), *np.max(highs, axis=0).tolist()],
            "walkable": walkable, "walkable_metadata": metadata,
            "cells": [{"id": region_id, "bounds_cm": region.tolist(),
                       "intersecting_polygon_ids": region_ids,
                       "membership": "conservative polygon AABB overlap; no clipping or removal"}],
            "landmarks": lm,
            "reference": {"geometry_sha256": ref["geometry_sha256"], "source": ref.get("source"),
                          "alignment": ref.get("alignment")},
            "survey_provenance": {**nav_source, "landmarks": "explicit caller boxes, not source geometry or inferred truth"},
            "limitations": [
                "The caller supplies the entire playable NAV/annotation; no completeness inference is made.",
                "Region only controls fidelity focus, never filters the full-map navigation.",
                "Walkable annotation/NAV does not certify collision, path clearance, visibility, or live client behavior.",
                "Unprovided landmark or cover geometry is not invented."
            ]}


def run(args):
    if args.out.suffix.lower() != ".json":
        raise ValueError("Choose a new .json survey output.")
    if args.nav is not None and (args.walkable_part or args.walkable_selection is not None):
        raise ValueError("Choose exactly one navigation evidence mode.")
    (dest,) = output_paths((args.out,), inputs=(args.reference, args.nav, args.walkable_selection, args.landmarks))
    if dest.exists() or args.out.is_symlink():
        raise ValueError("Existing survey output is never replaced.")
    ref = refscene.read_ref(args.reference)
    nav = parse_nav16(_regular_bytes(args.nav, MAX_INPUT)) if args.nav is not None else None
    selection_raw = _regular_bytes(args.walkable_selection, MAX_JSON) if args.walkable_selection is not None else None
    landmarks_raw = _regular_bytes(args.landmarks, MAX_JSON) if args.landmarks is not None else None
    full = build_survey(ref, region=args.region, region_id=args.region_id, nav=nav,
                        walkable_parts=args.walkable_part,
                        selection=json.loads(selection_raw) if selection_raw is not None else (),
                        landmarks=json.loads(landmarks_raw) if landmarks_raw is not None else ())
    prov = full["survey_provenance"]
    if nav is not None:
        prov["nav_file"] = args.nav.name
    if selection_raw is not None:
        prov["selection_sha256"] = hashlib.sha256(selection_raw).hexdigest()
    if landmarks_raw is not None:
        prov["landmarks_sha256"] = hashlib.sha256(landmarks_raw).hexdigest()
    encoded = refscene.encoded(full)
    if len(encoded) > MAX_INPUT:
        raise ValueError("Survey exceeds 64 MiB output budget; simplify explicit navigation mesh.")
    with lock_outputs((dest,)):
        if dest.exists():
            raise ValueError("Existing survey output is never replaced.")
        atomic_write(dest, encoded)
    return {"schema": SCHEMA, "walkable_polygons": len(full["walkable"]),
            "region_polygon_aabb_overlaps": len(full["cells"][0]["intersecting_polygon_ids"]),
            "roi_cm": full["roi_cm"], "whole_play_floor_bounds_cm": full["whole_play_floor_bounds_cm"],
            "landmark_count": len(full["landmarks"]), "survey_provenance": prov,
            "output_sha256": hashlib.sha256(encoded).hexdigest()}
