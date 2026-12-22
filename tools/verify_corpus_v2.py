#!/usr/bin/env python3
"""Verify the frozen Dot V2 main corpus without loading any author adapters."""

import argparse
from collections import defaultdict
from copy import deepcopy
from hashlib import file_digest, sha256
from itertools import zip_longest
import json
from math import atan2, degrees
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "tests/corpus_v2/lock.json"
PEOPLE = "ABCDE"
STAGES = ("X", "Y", "XE", "YE", "O", "L", "W", "T")


class Difference(ValueError):
    def __init__(self, field, expected, actual):
        self.detail = {"field": field, "expected": expected, "actual": actual}
        super().__init__(field)


def same(field, expected, actual):
    """Report the first differing field, not the entire document."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        same(field + ".keys", sorted(expected), sorted(actual))
        for k in expected:
            same(f"{field}.{k}", expected[k], actual[k])
    elif isinstance(expected, list) and isinstance(actual, list):
        same(field + ".length", len(expected), len(actual))
        for i, (e, a) in enumerate(zip(expected, actual)):
            same(f"{field}[{i}]", e, a)
    elif expected != actual or (isinstance(expected, bool) != isinstance(actual, bool)):
        if isinstance(expected, str) and isinstance(actual, str) and max(len(expected), len(actual)) > 120:
            offset = next(i for i, (e, a) in enumerate(zip_longest(expected, actual)) if e != a)
            field += f"@character:{offset}"
            expected, actual = expected[max(0, offset-20):offset+40], actual[max(0, offset-20):offset+40]
        raise Difference(field, expected, actual)


def digest(blob):
    return sha256(blob).hexdigest()


def file_hash(path):
    if not path.is_file():
        raise Difference(str(path), "a local corpus/resource file", "missing")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def attempts(path):
    rows = {}
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        key = (row["who"], row.get("case", row.get("phase")), row.get("attempt", 1))
        if key in rows:
            raise Difference(f"{path.name}:{i}", "unique subject, stage and attempt", list(key))
        rows[key] = row
    return rows


def row_pairs(who, stage, evidence):
    if stage in ("X", "Y", "XE", "YE", "T"):
        names = {"X": ("A", "B"), "Y": ("A", "B"), "XE": ("edited",),
                 "YE": ("edited",), "T": ("small", "large")}[stage]
        for name in names:
            label = {"small": "N7", "large": "N11"}.get(name, name)
            yield f"{stage[0]}_{who}_{label}", evidence[name]
    else:
        yield f"O_{who}_{stage}", evidence


def byte_count(s):
    return len(s.encode("utf-8"))


def cost(rows):
    groups = defaultdict(set)
    categories = {"select": "selection", "O": "garden", "L": "garden", "W": "garden", "T": "gallery"}
    visible = authored = expanded = substituted_author = cards = receipts = 0
    cli_calls = cli_stdout = 0
    for (who, stage, _), row in rows.items():
        category = categories.get(stage, stage[0])
        if category != "selection":
            if row["ok"]:
                groups[row["author"], category].add(stage)
            cli_calls += len(row["cli"])
            cli_stdout += sum(x["bytes"] for x in row["cli"])
        answer, source = row["answer"], row.get("author_source")
        cards += byte_count(row["prompt"])
        receipts += byte_count(row.get("feedback", ""))
        visible += byte_count(answer)
        authored += byte_count(answer if source is None else source)
        if source is not None:
            expanded += byte_count(answer)
            substituted_author += byte_count(source)
    required = {"X": {"X", "XE"}, "Y": {"Y", "YE"}, "garden": {"O", "L", "W"}, "gallery": {"T"}}
    completed = sum(all(x in groups[w, cat] for x in need) for cat, need in required.items() for w in PEOPLE)
    total = cards + receipts + authored
    return {
        "unit": "UTF-8 bytes, only recorded visible exchange, selection counted once per subject",
        "cards": cards, "receipts": receipts, "submitted_text": visible, "author_source": authored,
        "separately_recorded_author_source": substituted_author,
        "separately_recorded_mechanical_expansion": expanded,
        "author_exchange_numerator": total,
        "successful_chains_denominator": completed,
        "planned_chains": len(PEOPLE) * len(required),
        "author_exchange_per_success": total / completed if completed else None,
        "internal_cli": {"calls": cli_calls, "stdout_bytes": cli_stdout},
        "exact_billing": None,
    }


def verify_log(rows):
    same("attempts.keys", sorted((w, stage, 1) for w in PEOPLE for stage in (*STAGES, "select")),
         sorted(rows))
    limits = {}
    for (who, stage, _), row in rows.items():
        field = f"attempts.{who}.{stage}"
        same(field + ".ok", True, row["ok"])
        if stage == "select":
            same(field + ".answer_ids", ["12088", "16052"], re.findall(r"\d+", row["answer"]))
            continue
        same(field + ".prompt_bytes", row["input_utf8"], byte_count(row["prompt"]))
        same(field + ".answer_bytes", row["output_utf8"], byte_count(row["answer"]))
        same(field + ".feedback", "Принято.", row["feedback"])
        owner = PEOPLE[(PEOPLE.index(who) - 1) % len(PEOPLE)] if stage in ("XE", "YE", "L", "W") else who
        same(field + ".owner", owner, row["author"])
        for key, evidence in row_pairs(owner, stage, row["evidence"]):
            limits[key] = evidence
    stats = cost(rows)
    same("authorship.B.gallery.author_source_bytes", 941, stats["separately_recorded_author_source"])
    same("authorship.B.gallery.expansion_bytes", 2256, stats["separately_recorded_mechanical_expansion"])
    return limits, stats


def zip_names(z, names):
    same(z.filename + ".members", sorted(names), sorted(z.namelist()))


def verify_pair(key, binary, receipt, expected, reference_receipt=None):
    map_hash = digest(binary)
    meta = json.loads(receipt)
    same(key + ".receipt.pugc_sha256", map_hash, meta["pugc_sha256"])
    same(key + ".receipt.schema", 2, meta["schema"])
    for i, row in enumerate(meta["instances"]):
        if not isinstance(row["id"], str) or not row["id"]:
            raise Difference(f"{key}.receipt.instances[{i}].id", "nonempty string", row["id"])
    ids = [row["id"] for row in meta["instances"]]
    same(key + ".receipt.unique_ids", len(ids), len(set(ids)))
    same(key + ".receipt.instances", expected["n"], len(ids))
    if reference_receipt is not None:
        same(key + ".receipt", {k: v for k, v in reference_receipt.items() if k != "pugc_sha256"},
             {k: v for k, v in meta.items() if k != "pugc_sha256"})
    same(key + ".pugc.sha256", expected["sha"], map_hash)
    same(key + ".pugc.json.sha256", expected["side"], digest(receipt))
    return meta


def references(src, manifest, rows, evidences, work):
    cross = read(src / "cross.json")
    known = {r["key"]: r for r in cross["files"]}
    same("cross.pairs", manifest["counts"]["pairs"], len(known))
    same("cross.unique_pair_keys", len(cross["files"]), len(known))
    same("cross.placements", manifest["counts"]["placements"], sum(x["n"] for x in known.values()))
    same("cross.unique_map_sha", manifest["counts"]["unique_map_sha"], len({x["sha"] for x in known.values()}))
    same("cross.evidence.keys", sorted(known), sorted(evidences))
    metas = {}
    work.mkdir()
    with ZipFile(src / "native-pairs.zip") as z:
        zip_names(z, [k + suffix for k in known for suffix in (".pugc", ".pugc.json")])
        for key, item in known.items():
            same(key + ".attempt_pair", [item["sha"], item["side"]], evidences[key]["pair"])
            binary, receipt = (z.read(key + ext) for ext in (".pugc", ".pugc.json"))
            metas[key] = verify_pair(key, binary, receipt, item)
            (work / (key + ".pugc")).write_bytes(binary)
            (work / (key + ".pugc.json")).write_bytes(receipt)
    for w in PEOPLE:
        for stage in "LW":
            editor = PEOPLE[(PEOPLE.index(w) + 1) % len(PEOPLE)]
            row = rows[editor, stage, 1]["evidence"]
            for prev in ("O" if stage == "L" else "OL"):
                pair = known[f"O_{w}_{prev}"]
                same(f"{w}/{stage}.preserved.{prev}", [pair["sha"], pair["side"]], row["preserved_pairs"][prev])
    return known, metas


def toolkit(*args, failure=None, data=None):
    cmd = [sys.executable, "-B", "-m", "pugc_toolkit", "--json", *map(str, args)]
    run = subprocess.run(cmd, cwd=ROOT, input=data, text=True, encoding="utf-8", capture_output=True, timeout=90)
    try:
        result = json.loads(run.stdout)
    except ValueError:
        raise Difference(str(args[0]) + ".cli", "JSON response", (run.stderr or run.stdout)[:200]) from None
    codes = [d.get("code") for d in result.get("diagnostics", ())]
    if failure is None and run.returncode:
        first = result.get("diagnostics", [{}])[0] if codes else {}
        raise Difference(str(args[0]) + ".cli", "successful command", {
            "exit_code": run.returncode, "code": first.get("code"), "message": first.get("message")})
    if failure is not None:
        same(str(args[0]) + ".exit_code", failure[0], run.returncode)
        if failure[1] not in codes:
            raise Difference(str(args[0]) + ".diagnostics", failure[1], codes)
    return result["data"]


def frames(src, known, metas, work, full, count):
    results = read(src / "frames.json")
    names = [f"{r['who']}-{r['view']}" for r in results]
    same("frames.count", count, len(names))
    same("frames.names", [f"{w}-{v}" for w in PEOPLE for v in ("iso", "plan", "walk")], sorted(names))
    with ZipFile(src / "native-views.zip") as z:
        zip_names(z, [k + e for k in names for e in (".png", ".pick")])
        for row, key in zip(results, names):
            png, index = (z.read(key + e) for e in (".png", ".pick"))
            same(key + ".pick.magic", "PUGCPICK", index[:8].decode("ascii", errors="replace"))
            size, = struct.unpack("<I", index[8:12])
            header = json.loads(index[12:12+size])
            pair_key = f"O_{row['who']}_O"
            same(key + ".map", known[pair_key]["sha"], row["pugc_sha256"])
            for field in ("pugc_sha256", "frame_sha256", "coverage", "resolution"):
                same(f"{key}.pick.{field}", row[field], header[field])
            same(key + ".png.sha256", row["frame_sha256"], digest(png))
            same(key + ".pick.bytes", row["index_bytes"], len(index))
            same(key + ".pick.instances", [[x["id"], x["objectId"]] for x in metas[pair_key]["instances"]],
                 header["instances"])
            if full:
                png_path, pick_path = (work / (key + e) for e in (".png", ".pick"))
                png_path.write_bytes(png)
                pick_path.write_bytes(index)
                hit = row["nearest_hit"]
                same(key + ".pick.hit", hit, toolkit("pick", pick_path, "--frame", png_path, "--pixel", *hit["pixel"]))


def historical_controls(src, count):
    rows = read(src / "garden-controls.json")
    same("historical_controls.count", count, len(rows))
    same("historical_controls.keys", sorted((f, s, b) for f in "BPQGH" for s in "OLW" for b in (False, True)),
         sorted((row[0], row[1], row[2]) for row in rows))
    for form, stage, expected, observed, error, pair in rows:
        key = f"historical_controls.{form}.{stage}.{expected}"
        same(key + ".recorded_outcome", expected, observed)
        same(key + ".has_failure_reason", not expected, bool(error))
        same(key + ".has_output_pair", expected, bool(pair))


def candidate(directory, rows, known, metas):
    actual = attempts(directory / "attempts.jsonl")
    same("candidate.attempts.keys", sorted(rows), sorted(actual))
    for key, row in rows.items():
        for field in ("prompt", "answer", "author_source", "feedback", "ok", "error"):
            same(f"candidate.{key}.{field}", row.get(field), actual[key].get(field))
    candidate_ev, _ = verify_log(actual)
    for key, item in known.items():
        same(key + ".candidate.attempt_pair", [item["sha"], item["side"]], candidate_ev[key]["pair"])
    with ZipFile(directory / "native-pairs.zip") as z:
        zip_names(z, [k + e for k in known for e in (".pugc", ".pugc.json")])
        for key, item in known.items():
            verify_pair(key, z.read(key + ".pugc"), z.read(key + ".pugc.json"), item, metas[key])


def game_and_id(project, key, baseline, meta, field="semantic"):
    same(f"{field}.{key}.game", baseline, project["game"])
    same(f"{field}.{key}.ids", [[r["id"], r["objectId"]] for r in meta["instances"]],
         [[r["id"], r["objectId"]] for r in project["instances"]])


def gallery_geometry(key, project, ev, bounds=None):
    parts = {r["id"]: r for r in project["instances"]}
    same(key + ".gallery.part_count", ev["objects"], len(parts))
    for role, part in ev["ids"].items():
        i_txt, which = role.split(".")
        i = int(i_txt)
        x, w, h = 38800 + 200*i, 320 + 40*(i % 3), 1.10 + .12*(i % 3)
        z = 1058.59375
        expected = {"low": [12088, x, 51000-w, z], "high": [12088, x + (30 if i == 2 else 0), 51000+w, z],
                    "slab": [13001, x-100, 51000+w+50, z + 311.4501*h]}[which]
        row = parts[part]
        p = row["spawnTransform"]["translation"]
        label = "pivot" if which == "slab" else "exception" if which == "high" and i == 2 else "position"
        same(f"{key}.{role}.objectId", expected[0], row["objectId"])
        for axis, value in zip("xyz", expected[1:]):
            if abs(value - p[axis]) > .08:
                raise Difference(f"{key}.{role}.{label}.{axis}", value, p[axis])
        if bounds is not None:
            lo, hi = bounds[part]
            height = z + 311.4501*h
            values = [(lo[2], height, .15)] if which == "slab" else [(hi[2], height, .15)]
            if which == "slab":
                values.extend(zip((*lo[:2], *hi[:2]), (x-100, 51000-w-50, x+100, 51000+w+50), (1.1,)*4))
            for i_check, (value, target, tolerance) in enumerate(values):
                if abs(value - target) > tolerance:
                    raise Difference(f"{key}.{role}.native_bounds[{i_check}]", target, value)


def garden_edit(key, old, new, stage):
    expected, actual = deepcopy(old["instances"]), deepcopy(new["instances"])
    for before, after in zip(expected, actual):
        a, b = before["spawnTransform"], after["spawnTransform"]
        if stage == "L" and before["id"] == "turn":
            delta = degrees(2 * (atan2(b["rotation"]["z"], b["rotation"]["w"]) -
                                 atan2(a["rotation"]["z"], a["rotation"]["w"])))
            if abs((delta - 17 + 180) % 360 - 180) > 1e-4:
                raise Difference(key + ".turn.yaw_delta", 17, delta)
            same(key + ".turn.xy", [0, 0], [b["rotation"][d] for d in "xy"])
            a["rotation"] = b["rotation"]
        if stage == "W" and before["objectId"] == 16052:
            a["translation"]["x"] += 70
        # Original native metadata is opaque except the deliberately changed transform.
        before["game_original"]["spawnTransform"] = before["spawnTransform"]
    same(key + ".garden.instances", expected, actual)


def checks_for(key, evidence):
    fields = ("id", "type", "min_cm", "max_cm", "tolerance_cm")
    return {"schema": 1, "checks": [
        {k: v for k, v in row.items() if k in fields} if row["type"] == "clear_volume" else row
        for row in evidence[key]["checks"]
    ]}


def repeat(src, temp, meshes, known, metas, evidence):
    # Public import/build is the supported, byte-exact saved-project replay.
    # It consumes the frozen layout, not the historical author program.
    empty = read(ROOT / "tests/corpus_v2/base.json")
    projects = {}
    outputs = temp / "outputs"
    outputs.mkdir()
    for key, exp in known.items():
        saved, output, project = (src / (key + ".pugc"), outputs / (key + ".pugc"), temp / (key + ".json"))
        toolkit("import", saved, project)
        doc = projects[key] = read(project)
        game_and_id(doc, key, empty["game"], metas[key])
        if key.startswith("T_"):
            items = toolkit("inspect", project, "--list", "--limit", 64, "--meshes", meshes)
            same(key + ".bounds.coverage", "complete", items["coverage"])
            gallery_geometry(key, doc, evidence[key], {r["id"]: r["bounds_cm"] for r in items["placements"]})
        toolkit("build", project, output)
        verify_pair(key + ".rebuilt", output.read_bytes(), Path(str(output) + ".json").read_bytes(), exp, metas[key])
        verified = toolkit("verify", output, "-", "--meshes", meshes, data=json.dumps(checks_for(key, evidence)))
        same(key + ".verify.pugc_sha256", exp["sha"], verified["pugc_sha256"])
        same(key + ".verify.coverage", "complete", verified["coverage"])
        same(key + ".verify.valid", True, verified["valid"])
    for w in PEOPLE:
        for a, b in (("O", "L"), ("L", "W")):
            garden_edit(f"O_{w}_{b}", projects[f"O_{w}_{a}"], projects[f"O_{w}_{b}"], b)
        for role, part in evidence[f"T_{w}_N7"]["ids"].items():
            same(f"T_{w}.shared_id.{role}", part, evidence[f"T_{w}_N11"]["ids"][role])
    # The square journal preserved the original lowered recipes: replay them from
    # the frozen base and freshly published B variants, not from imported output.
    for axis in "XY":
        for w in PEOPLE:
            directory = temp / f"square-{axis}-{w}"
            directory.mkdir()
            base = ROOT / "tests/corpus_v2/base.json"
            for name in ("A", "B", "edited"):
                key = f"{axis}_{w}_{name}"
                output = directory / (name + ".pugc")
                if name == "edited":
                    base = directory / "edit.json"
                    toolkit("import", directory / "B.pugc", base)
                recipe = deepcopy(evidence[key]["recipe"])
                # Imported project revision includes its current absolute source path.
                recipe["base_sha256"] = toolkit("inspect", base)["project_sha256"]
                result = toolkit("compose", base, "-", "--meshes", meshes,
                                 "--out", output, "--expect-pugc-sha256", known[key]["sha"], data=json.dumps(recipe))
                same(key + ".compose.publication", "published", result["publication"])
                verify_pair(key + ".composed", output.read_bytes(), Path(str(output) + ".json").read_bytes(), known[key],
                            metas[key])
    return projects, outputs


def live_controls(projects, outputs, metas, evidence, temp, meshes):
    key = "T_A_N7"
    base = projects[key]
    ev = evidence[key]
    results = {}

    def must_reject(name, field, action):
        try:
            action()
        except Difference as error:
            same(f"controls.{name}.first_difference", field, error.detail["field"])
            results[name] = {"expect": "reject", "observed": "reject", **error.detail}
            return
        raise Difference(f"controls.{name}", "reject", "accept")

    p = deepcopy(base)
    p["instances"][0]["id"] = "foreign"
    must_reject("foreign_id", f"semantic.{key}.ids[0][0]", lambda: game_and_id(p, key, base["game"], metas[key]))
    # An extension unknown to the oracle is just as protected as a familiar field.
    opaque = deepcopy(base)
    opaque["game"]["fixtureExtension"] = {"data": [True, "ёж", None]}
    game_and_id(opaque, key, opaque["game"], metas[key])
    p = deepcopy(opaque)
    p["game"]["fixtureExtension"]["data"][1] = "a"
    must_reject("opaque_game_fields", f"semantic.{key}.game.fixtureExtension.data[1]",
                lambda: game_and_id(p, key, opaque["game"], metas[key]))
    for name, role, field, delta in (("wrong_pivot", "0.slab", "pivot", 100),
                                      ("lost_correction", "2.high", "exception", -30)):
        p = deepcopy(base)
        part = next(x for x in p["instances"] if x["id"] == ev["ids"][role])
        part["spawnTransform"]["translation"]["x"] += delta
        must_reject(name, f"{key}.{role}.{field}.x", lambda: gallery_geometry(key, p, ev))
    empty = temp / "missing-geometry.zip"
    # Leave the pillars measurable but remove the actual roof mesh.
    with ZipFile(meshes) as full, ZipFile(empty, "w") as incomplete:
        for member in full.namelist():
            if member != "bp-mesh/13001.bin.gz":
                incomplete.writestr(member, full.read(member))
    missing = toolkit("verify", outputs / (key + ".pugc"), "-", "--meshes", empty,
                      failure=(4, "clear_volume_unavailable"), data=json.dumps(checks_for(key, evidence)))
    same("controls.unsupported_geometry.coverage", "partial", missing["coverage"])
    same("controls.unsupported_geometry.object_ids", [13001], sorted(
        {row["object_id"] for check in missing["checks"] for row in check["missing_geometry"]}))
    results["unsupported_geometry"] = {"expect": "reject", "observed": "reject", "exit_code": 4}
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--corpus", required=True, type=Path, help="local locked experiment results directory")
    p.add_argument("--candidate", type=Path, help="optional independently produced results directory")
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--meshes", type=Path, help="local locked study/kit.zip; enables full saved-project replay")
    modes.add_argument("--archive-only", action="store_true", help="check recorded evidence only, not a replay")
    p.add_argument("--assets", type=Path, help="also validate the three local upstream LFS resources")
    args = p.parse_args()
    manifest = read(LOCK)
    try:
        same("lock.schema", 1, manifest["schema"])
        same("lock.selections", len(PEOPLE), manifest["counts"]["selections"])
        same("lock.submissions", len(PEOPLE) * len(STAGES), manifest["counts"]["submissions"])
        for name, expected in manifest["files"].items():
            same(name + ".sha256", expected, file_hash(args.corpus / name))
        same("base.json.sha256", manifest["base_sha256"], file_hash(LOCK.with_name("base.json")))
        meshes = args.meshes.resolve() if args.meshes else None
        if meshes:
            same("geometry.fixture_sha256", manifest["geometry"]["fixture_sha256"], file_hash(meshes))
        if args.assets:
            for name, expected in manifest["geometry"]["source_sha256"].items():
                same(name + ".sha256", expected, file_hash(args.assets / name))
        rows = attempts(args.corpus / "attempts.jsonl")
        ev, stats = verify_log(rows)
        with TemporaryDirectory(prefix="pugc-v2-oracle-") as directory:
            temp = Path(directory)
            source = temp / "archived"
            known, metas = references(args.corpus, manifest, rows, ev, source)
            frames(args.corpus, known, metas, temp, bool(meshes), manifest["counts"]["frames"])
            historical_controls(args.corpus, manifest["counts"]["historical_controls"])
            if args.candidate:
                candidate(args.candidate, rows, known, metas)
            controls = {}
            if meshes:
                projects, outputs = repeat(source, temp, meshes, known, metas, ev)
                controls = live_controls(projects, outputs, metas, ev, temp, meshes)
        report = {
            "status": "verified" if meshes else "archive_verified",
            "corpus": manifest["corpus"],
            "revision": manifest["revision"],
            "cards_bound_to_frozen_log": manifest["counts"]["submissions"],
            "source_selections": manifest["counts"]["selections"],
            "archive_pairs": len(known),
            "rebuilt_pairs": len(known) if meshes else None,
            "recomposed_from_recorded_recipes": 30 if meshes else None,
            "paired_frames": manifest["counts"]["frames"],
            "historical_controls_verified_as_records": manifest["counts"]["historical_controls"],
            "live_controls": controls,
            "live_control_summary": {"matched": len(controls), "planned": 5} if meshes else None,
            "candidate_compared": bool(args.candidate),
            "candidate_cards_matched": manifest["counts"]["submissions"] if args.candidate else None,
            "upstream_lfs_verified": len(manifest["geometry"]["source_sha256"]) if args.assets else None,
            "cost": stats,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Difference as error:
        report = {"status": "mismatch", "difference": error.detail}
    except (OSError, ValueError, KeyError, TypeError, struct.error, BadZipFile, subprocess.TimeoutExpired) as error:
        report = {"status": "incomplete", "error": f"{type(error).__name__}: {str(error)[:250]}"}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    sys.exit(main())
