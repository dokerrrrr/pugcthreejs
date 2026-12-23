"""Measure the visible render evidence without opening a browser or a scene."""
from math import ceil, isfinite
from struct import iter_unpack

from . import cli_protocol as cli
from .pick_index import SURFACES, _arg_error, _placement, read_pair, unavailable
from .source_ref import is_sha256
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths


def _stats(pixels, width, rect, codes=None, within=None):
    x0, y0, x1, y1 = rect
    stats = {}
    plane = memoryview(pixels)
    for y in range(y0, y1):
        start = y * width * 3
        for x, (r, g, b) in enumerate(iter_unpack("<BBB", plane[start + x0 * 3:start + x1 * 3]), x0):
            code = r | g << 8 | b << 16
            if codes is not None and code not in codes:
                continue
            row = stats.get(code)
            hit = bool(within and within[0] <= x < within[2] and within[1] <= y < within[3])
            if row is None:
                # count,min-x,min-y,max-x,max-y,sum-x,sum-y,control-x,control-y,within-count
                stats[code] = [1, x, y, x, y, x, y, x, y, int(hit)]
            else:
                row[0] += 1
                row[1] = min(row[1], x)
                row[3] = max(row[3], x)
                row[4] = y
                row[5] += x
                row[6] += y
                row[9] += hit
    return stats


def _rect(args, resolution):
    width, height = resolution
    if args.rect is None:
        return [0, 0, width, height]
    x0, y0, x1, y1 = args.rect
    if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
        raise cli.CliError(cli.INVALID, "pick_rect_out_of_bounds", "Rectangle must be nonempty and inside the PNG.",
                           "Use X0 Y0 X1 Y1 with right and bottom excluded.", path=args.frame, field="--rect")
    return args.rect


def _within(args, resolution):
    if args.within is None:
        return None
    a, b, c, d = args.within
    if not all(map(isfinite, args.within)) or not (0 <= a < c <= 1 and 0 <= b < d <= 1):
        raise _arg_error("--within needs an ordered normalized frame rectangle in [0, 1].")
    width, height = resolution
    # A pixel belongs to the rectangle iff its center is inside it.
    return [ceil(a * width - .5), ceil(b * height - .5), ceil(c * width - .5), ceil(d * height - .5)]


def _row(header, code, stat, area, within):
    row = _placement(header, code)
    if not stat:
        return {**row, "status": "not_visible", "visible_px": 0, "fraction_area": 0}
    n, x0, y0, x1, y1, sx, sy, x, y, n_within = stat
    row.update(status="visible", visible_px=n, fraction_area=round(n / area, 6),
               bbox_px=[x0, y0, x1 + 1, y1 + 1], center_px=[round(sx / n + .5, 4), round(sy / n + .5, 4)],
               sample_px=[x, y])
    if within is not None:
        row.update(within_px=n_within, fraction_of_visible_within=round(n_within / n, 6))
    return row


def run(args, expect):
    if not 1 <= args.limit <= 100 or args.offset < 0:
        raise _arg_error("Use limit from 1 to 100 and nonnegative offset.")
    if args.visible is None and (args.min_visible_px is not None or args.within is not None):
        raise _arg_error("--min-visible-px and --within require --visible ID.")
    if args.min_visible_px is not None and args.min_visible_px < 1:
        raise _arg_error("--min-visible-px must be positive.")
    if ((args.mask_frame or args.mask_index) and
            (not (args.mask_frame and args.mask_index) or args.visible is None or len(args.visible) != 1)):
        raise _arg_error("Use --mask-frame and --mask-index with exactly one --visible ID.")
    if args.visible is not None and len(set(args.visible)) != len(args.visible):
        raise _arg_error("Give distinct placement IDs.")
    header, pixels = read_pair(args.index, args.frame, expect=expect)
    rect = _rect(args, header["resolution"])
    within = _within(args, header["resolution"])
    area = (rect[2] - rect[0]) * (rect[3] - rect[1])
    info = header.get("observation", {})
    material = info.get("material_coverage", "unknown")
    alpha = info.get("alpha_cutouts", "unverified")
    data = {"kind": "observations", "coverage": header["coverage"], "material_coverage": material, "alpha_cutouts": alpha,
            "rect_px": rect, "area_px": area, "resolution": header["resolution"], "origin": "top_left",
            "pugc_sha256": header["pugc_sha256"], "frame_sha256": header["frame_sha256"]}
    if header["project_sha256"]:
        data["project_sha256"] = header["project_sha256"]
    if within is not None:
        data["within_px"] = within
    if pixels is None:
        return unavailable(args.index, {**data, "kind": "unknown", "status": "unavailable"})
    if info.get("target_only"):
        data["mask_target"] = info["target_only"]
        if args.min_visible_px is not None or args.mask_frame:
            raise _arg_error("A target-only mask is not the complete view for a visibility condition.")
    if args.min_visible_px is not None and not all(is_sha256(info.get(key))
            for key in ("camera_sha256", "render_profile_sha256", "render_fingerprint")):
        return cli.response({**data, "kind": "unknown", "coverage": "partial", "status": "unavailable"},
                            exit_code=cli.RESOURCE, diagnostics=[cli.diagnostic(
            "pick_observation_unbound", "This older index does not record camera and profile hashes.",
            "Render the current map with preview --pick-index before testing a visibility condition.", path=args.index)])
    if args.require_alpha and (material != "complete" or alpha != "verified"):
        return cli.response({**data, "kind": "unknown", "coverage": "partial", "status": "unavailable"},
                            exit_code=cli.RESOURCE, diagnostics=[cli.diagnostic(
            "pick_alpha_unavailable", "Alpha cutouts are not verified for this frame.",
            "Render with complete textured materials, then use the paired new observation.", path=args.index)])
    code_by_id = {row[0]: i for i, row in enumerate(header["instances"], len(SURFACES))}
    known = None if args.visible is None else {code_by_id[key] for key in args.visible if key in code_by_id}
    unknown = [] if args.visible is None else [key for key in args.visible if key not in code_by_id]
    stats = _stats(pixels, header["resolution"][0], rect, known, within)
    rows = [_row(header, code, stats.get(code), area, within)
            for code in (known if known is not None else stats) if code >= len(SURFACES)]
    rows.sort(key=lambda row: (-row["visible_px"], row["instance_id"]))
    diagnostics, exit_code = [], 0
    if unknown:
        rows.extend({"instance_id": key, "status": "unknown_id"} for key in sorted(unknown))
        diagnostics.append(cli.diagnostic("pick_instance_unknown", "The frame table lacks a requested ID.",
                                          "Use the exact ID from this scene.", path=args.index, instance_id=unknown[0]))
        exit_code = cli.INVALID
    if args.min_visible_px is not None:
        evidence = {key: info[key] for key in ("camera_sha256", "render_profile_sha256", "render_fingerprint")
                    if key in info}
        data["condition"] = {"min_visible_px": args.min_visible_px, "alpha_reliable": material == "complete" and alpha == "verified", **evidence}
        failed = [row for row in rows if "visible_px" in row and row["visible_px"] < args.min_visible_px]
        if failed:
            diagnostics.append(cli.diagnostic("pick_visibility_below_minimum", "Observed visibility is below the minimum.",
                                              "Evaluate the next candidate from the same camera.", path=args.index,
                                              instance_id=failed[0]["instance_id"]))
            exit_code = exit_code or cli.FINDINGS
        data["condition"]["status"] = "unknown" if unknown else "fail" if failed else "pass"
    page = rows[args.offset:args.offset + args.limit]
    data.update(rows=page, total=len(rows), next_offset=args.offset + args.limit if args.offset + args.limit < len(rows) else None)
    if args.rect is not None:
        data["surfaces_px"] = {label: stats[i][0] if i in stats else 0 for i, label in enumerate(SURFACES)}
        data["placements_px"] = sum(row["visible_px"] for row in rows)
    if args.mask_frame and not unknown:
        data["silhouette"] = _compare_mask(args, header, pixels, code_by_id[args.visible[0]])
    artifacts = {}
    if args.source_ref_out:
        if exit_code or len(page) != 1 or not page[0].get("visible_px") or "source_ref" not in page[0]:
            raise _arg_error("Export only one visible indexed placement; use --limit 1.")
        destination, = output_paths((args.source_ref_out,), inputs=(args.index, args.frame, args.map, args.mask_frame, args.mask_index))
        with lock_outputs((destination,)):
            if destination.exists():
                raise _arg_error("Choose a new source-ref filename.")
            atomic_write(destination, json_bytes(page[0]["source_ref"]))
        artifacts["source_ref"] = destination
    return cli.response(data, artifacts=artifacts, diagnostics=diagnostics, exit_code=exit_code)



def _compare_mask(args, header, pixels, target_code):
    scene = header.get("observation", {})
    mask, target = read_pair(args.mask_index, args.mask_frame)
    info = mask.get("observation", {})
    keys = ("camera_sha256", "render_profile_sha256", "render_fingerprint", "mesh_sha256", "material_sha256")
    if (mask["pugc_sha256"] != header["pugc_sha256"] or mask["project_sha256"] != header["project_sha256"]
            or mask["resolution"] != header["resolution"] or info.get("target_only") != args.visible[0]
            or info.get("target_record_index") != target_code - len(SURFACES)
            or any(info.get(key) != scene.get(key) for key in keys)
            or any(not is_sha256(scene.get(key)) for key in keys[:3])
            or info.get("material_coverage") != scene.get("material_coverage")):
        raise cli.CliError(cli.FINDINGS, "pick_mask_mismatch",
                           "Mask target, original map, camera, resolution or profile differs from the complete view.",
                           "Render the mask with the same preview invocation as the complete view.", path=args.mask_index)
    if target is None:
        raise cli.CliError(cli.RESOURCE, "pick_coverage_partial", "Target mask geometry is incomplete.",
                           "Rerender the complete view and target mask.", path=args.mask_index)
    covered_by = {}
    visible, silhouette = 0, 0
    for (r, g, b), (mr, mg, mb) in zip(iter_unpack("<BBB", pixels), iter_unpack("<BBB", target), strict=True):
        visible_code = r | g << 8 | b << 16
        mask_code = mr | mg << 8 | mb << 16
        if mask_code != len(SURFACES):
            if mask_code or visible_code == target_code:
                raise cli.CliError(cli.FINDINGS, "pick_mask_mismatch",
                                   "A target fragment lies outside its paired silhouette mask.",
                                   "Recreate both observations in the same camera and render configuration.", path=args.mask_index)
            continue
        silhouette += 1
        if visible_code == target_code:
            visible += 1
        else:
            covered_by[visible_code] = covered_by.get(visible_code, 0) + 1
    occluders = [{"pixels": count, **(_placement(header, code) if code >= len(SURFACES)
                                    else {"surface": SURFACES[code]})}
                 for code, count in sorted(covered_by.items(), key=lambda pair: (-pair[1], pair[0]))]
    return {"target_px": silhouette, "retained_px": visible, "occluder_count": len(occluders),
            "fraction_of_silhouette": round(visible / silhouette, 6) if silhouette else None,
            "mask_frame_sha256": mask["frame_sha256"],
            "occluders": occluders if getattr(args, "full_report", None) else occluders[:3]}
