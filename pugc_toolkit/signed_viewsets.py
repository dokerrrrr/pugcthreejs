"""Bound a fixed comparison camera set to original PNGs and existing pick indices."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import cli_protocol as cli
from .resources import TEXTURES, file_sha256
from .source_ref import is_sha256
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import finite

SPEC = "pugc-viewset-spec/1"
MANIFEST = "pugc-viewset/1"
VIEWS = ("plan", "axon", "eye")
REQUIRED_LIGHT = {"style", "exposure", "sun_azimuth_deg", "sun_elevation_deg", "sun_intensity", "shadows"}


def _json_sha(value):
    return sha256(json_bytes(value)).hexdigest()


def _typed_error(code, message, action="Use the original capture and manifest.", *, path=None, field=None):
    raise cli.CliError(cli.FINDINGS, code, message, action, path=path, field=field)


def read_spec(spec):
    from .camera_motion import camera_record
    from .preview_tools import render_profile

    if (not isinstance(spec, dict) or set(spec) != {"schema", "resolution", "render_profile", "cameras"}
            or spec["schema"] != SPEC):
        raise ValueError(f"Expected {SPEC}, resolution, render_profile and cameras.")
    size = spec["resolution"]
    light = spec["render_profile"]
    cameras = spec["cameras"]
    if (not isinstance(size, list) or len(size) != 2 or any(type(v) is not int or not 1 <= v <= 2048 for v in size)):
        raise ValueError("Viewset resolution needs two integers from 1 to 2048.")
    if not isinstance(light, dict) or not REQUIRED_LIGHT <= light.keys():
        raise ValueError("Pin style, exposure, sun azimuth/elevation/intensity and shadows for all views.")
    light = render_profile(light["style"], {k: light[k] for k in sorted(light)})
    if not isinstance(cameras, dict) or set(cameras) != set(VIEWS):
        raise ValueError("Use exactly the plan, axon and eye camera slots.")
    poses, records = {}, {}
    for name in VIEWS:
        settings = cameras[name]
        if not isinstance(settings, dict):
            raise ValueError(f"Provide explicit settings for {name}.")
        extra = {"ground_z_cm", "eye_height_cm"} if name == "eye" else set()
        pose = {k: v for k, v in settings.items() if k not in extra}
        record, effective = camera_record(pose, size)
        eye, target = effective["eye_cm"], effective["target_cm"]
        if name == "plan" and (record["type"] != "ORTHO" or eye[:2] != target[:2] or eye[2] <= target[2]):
            _typed_error("viewset_projection_mismatch", "Plan needs a vertical downward orthographic camera.",
                         "Fix the explicit plan camera in the spec.", field="plan")
        if name == "axon" and (record["type"] != "ORTHO" or eye[:2] == target[:2] or eye[2] <= target[2]):
            _typed_error("viewset_projection_mismatch", "Axon needs an oblique downward orthographic camera.",
                         "Fix the explicit axon camera in the spec.", field="axon")
        if name == "eye":
            ground, height = settings.get("ground_z_cm"), settings.get("eye_height_cm")
            if (record["type"] == "ORTHO" or not finite(ground) or not finite(height) or not 0 < height <= 300
                    or abs(eye[2] - ground - height) > 1e-6 or eye[2] != target[2] or eye[:2] == target[:2]):
                _typed_error("viewset_projection_mismatch",
                             "Eye needs a level perspective camera at the stated ground Z plus eye height.",
                             "Fix the eye camera height and projection; ground Z is caller-declared.", field="eye")
            effective.update(ground_z_cm=ground, eye_height_cm=height)
        poses[name] = effective
        # Use the exact archived pose for the camera hash, including effective clipping.
        records[name] = camera_record({k: v for k, v in effective.items() if k not in extra}, size)[0]
    return {"schema": SPEC, "resolution": size, "render_profile": light, "cameras": poses}, records


def _conditions(spec, provenance):
    return {"spec": spec, "resources": provenance,
            "comparison": "matching slot cameras, resolution, rendering, resources and recorded runtime"}


def _resources(args, scene, coverage, bundle):
    external_textures = args.textures or (TEXTURES if args.mode == "textured" else None)
    environment = scene.manifest["environment"] or {}
    return {"mesh_sha256": scene.manifest["mesh_sha256"], "material_sha256": coverage.get("material_sha256"),
            "island_sha256": environment.get("island_sha256"),
            "web_assets_sha256": {name: sha256(data).hexdigest() for name, data in sorted(bundle.items())},
            "asset_profile_sha256": file_sha256(args.profile),
            "texture_archive_sha256": file_sha256(external_textures) if external_textures and external_textures.is_file() else None,
            "bindings_sha256": file_sha256(args.bindings) if args.bindings else None,
            "mode": args.mode, "binding_policy": args.binding_policy, "include_island": not args.no_island}


def capture(args, scene, coverage, diagnostics, status, island):
    from .pick_index import publish_frame, read_pair
    from .rendering import renderer
    from .three_cli import _observed, inputs
    from .web_assets import load_web_bundle

    if not is_sha256(args.expect_pugc_sha256) or args.expect_pugc_sha256 != scene.manifest["pugc_sha256"]:
        _typed_error("viewset_map_mismatch", "Viewset requires the exact requested saved map revision.",
                     "Use the SHA-256 of the intended PUGC.", path=args.pugc)
    spec, cameras = read_spec(json.loads(args.spec.read_bytes()))
    size, style = spec["resolution"], spec["render_profile"]
    resources = _resources(args, scene, coverage, load_web_bundle())
    expected = args.expect_pugc_sha256
    out, = output_paths([args.out], inputs=(*inputs(args), island, args.spec))
    # The viewset is delivered as one new directory; an incomplete set is never
    # confused with a previous successful collection at the same location.
    with lock_outputs((out,)), TemporaryDirectory(prefix=".pugc-viewset-", dir=out.parent) as temp:
        if out.exists():
            raise ValueError("Choose a new viewset output directory.")
        stage = Path(temp) / "ready"
        stage.mkdir()
        panels, unavailable = {}, []
        with renderer(scene, chromium=args.chromium, profile=style) as (render, (url,)):
            resources["chromium_version"] = render.page.context.browser.version
            contract = _conditions(spec, resources)
            contract_sha = _json_sha(contract)
            # Keep the native preview fingerprint so its matched target-only masks
            # work with these originals. Bind the stronger group contract separately.
            provenance = {"pugc_sha256": expected, "project_sha256": None,
                          "mesh_sha256": resources["mesh_sha256"], "material_sha256": resources["material_sha256"],
                          "island_sha256": resources["island_sha256"],
                          "renderer_sha256": resources["web_assets_sha256"]["/render.js"],
                          "render_profile_sha256": _json_sha(style)}
            for name in VIEWS:
                camera = cameras[name]
                frame, index = stage / f"{name}.png", stage / f"{name}.pick"
                observation = {**resources, **_observed(provenance, camera, size, coverage), "viewset_slot": name,
                               "viewset_contract_sha256": contract_sha}
                png, _, pixels = render.capture(url, frame, resolution=size, camera=camera,
                                                preset={"plan": "top", "axon": "iso", "eye": "approach"}[name],
                                                ids=None, island=not args.no_island,
                                                pick=coverage["geometry_coverage"] == "complete")
                hashes = publish_frame(frame, index, png=png, pixels=pixels, resolution=size,
                                       manifest=scene.manifest, observation=observation)
                read_pair(index, frame, expect={"pugc_sha256": expected, "viewset_slot": name,
                                               "viewset_contract_sha256": contract_sha})
                if pixels is None or coverage["material_coverage"] == "partial":
                    unavailable.append(name)
                panels[name] = {"projection": camera["type"], "camera_sha256": observation["camera_sha256"],
                                "render_fingerprint": observation["render_fingerprint"],
                                "geometry_coverage": coverage["geometry_coverage"],
                                "material_coverage": coverage["material_coverage"],
                                **hashes, "png_bytes": frame.stat().st_size, "index_bytes": index.stat().st_size}
        if file_sha256(args.pugc) != expected:
            _typed_error("viewset_map_mismatch", "Map changed during capture.", "Retry using a stable saved map.", path=args.pugc)
        if file_sha256(args.meshes) != resources["mesh_sha256"]:
            _typed_error("viewset_resource_changed", "Mesh archive changed during capture.",
                         "Retry using a stable mesh archive.", path=args.meshes)
        if out.exists():
            raise ValueError("Viewset output directory appeared during capture; choose a new name.")
        manifest = {"schema": MANIFEST, "pugc_sha256": expected, "contract_sha256": contract_sha,
                    "conditions": contract, "views": panels, "unavailable_views": unavailable,
                    "visual_quality": "not_rated", "client_collision": "unknown"}
        body = json_bytes(manifest)
        atomic_write(stage / "viewset.json", body)
        stage.rename(out)
    details = {"pugc_sha256": expected, "viewset_sha256": sha256(body).hexdigest(),
               "contract_sha256": contract_sha, "views": list(panels), "unavailable_views": unavailable,
               "coverage": "partial" if unavailable else "complete",
               "visual_quality": "not_rated"}
    return cli.response(details, artifacts={"viewset": out / "viewset.json",
                                            "frames": [out / f"{name}.png" for name in VIEWS],
                                            "indexes": [out / f"{name}.pick" for name in VIEWS]},
                        diagnostics=diagnostics, exit_code=cli.RESOURCE if unavailable else status)


def verify_viewset(path, *, expected=None, target=None):
    from .pick_index import read_pair

    payload = path.read_bytes()
    manifest = json.loads(payload)
    digest = sha256(payload).hexdigest()
    if expected is not None and expected != digest:
        _typed_error("viewset_manifest_mismatch", "The viewset differs from the requested manifest revision.", path=path)
    required = {"schema", "pugc_sha256", "contract_sha256", "conditions", "views", "unavailable_views",
                "visual_quality", "client_collision"}
    if (not isinstance(manifest, dict) or set(manifest) != required or manifest["schema"] != MANIFEST
            or not is_sha256(manifest["pugc_sha256"]) or not is_sha256(manifest["contract_sha256"])
            or manifest["visual_quality"] != "not_rated" or manifest["client_collision"] != "unknown"):
        raise ValueError(f"Expected a {MANIFEST} manifest; visual ratings never belong in capture metadata.")
    if target is not None and file_sha256(target) != manifest["pugc_sha256"]:
        _typed_error("viewset_map_mismatch", "Original frames do not belong to the supplied saved map.",
                     "Capture the intended map again.", path=target)
    contract = manifest["conditions"]
    if not isinstance(contract, dict) or not isinstance(contract.get("resources"), dict):
        raise ValueError("Missing viewset capture conditions.")
    spec, cameras = read_spec(contract["spec"])
    if _json_sha(contract) != manifest["contract_sha256"] or _json_sha(spec) != _json_sha(contract["spec"]):
        _typed_error("viewset_contract_mismatch", "Comparison conditions differ from their recorded contract.", path=path)
    views = manifest["views"]
    if not isinstance(views, dict) or set(views) != set(VIEWS):
        raise ValueError("Incomplete viewset slots.")
    unavailable = []
    for name in VIEWS:
        expected_row, camera = views[name], cameras[name]
        if expected_row["projection"] != camera["type"]:
            _typed_error("viewset_projection_mismatch", f"Wrong projection in {name} slot.", path=path, field=name)
        frame, index = path.with_name(f"{name}.png"), path.with_name(f"{name}.pick")
        camera_sha = _json_sha(camera)
        if (expected_row["camera_sha256"] != camera_sha or frame.stat().st_size != expected_row["png_bytes"]
                or index.stat().st_size != expected_row["index_bytes"]
                or file_sha256(frame) != expected_row["frame_sha256"] or file_sha256(index) != expected_row["index_sha256"]):
            _typed_error("viewset_artifact_mismatch", f"Original PNG/index/camera differs in {name} slot.",
                         path=path, field=name)
        header, pixels = read_pair(index, frame, expect={"pugc_sha256": manifest["pugc_sha256"],
                                                        "camera_sha256": camera_sha, "viewset_slot": name,
                                                        "viewset_contract_sha256": manifest["contract_sha256"],
                                                        "render_fingerprint": expected_row["render_fingerprint"]})
        observed = header.get("observation", {})
        if (header["resolution"] != spec["resolution"] or observed["render_profile_sha256"] != _json_sha(spec["render_profile"])
                or any(observed.get(k) != v for k, v in contract["resources"].items())
                or any(observed.get(k) != expected_row[k] for k in ("material_coverage", "geometry_coverage"))):
            _typed_error("viewset_contract_mismatch", f"Indexed render conditions differ in {name} slot.",
                         path=path, field=name)
        if pixels is None or observed.get("material_coverage") == "partial":
            unavailable.append(name)
    if unavailable != manifest["unavailable_views"]:
        _typed_error("viewset_contract_mismatch", "Unavailable view count differs from the pic/index records.", path=path)
    return manifest, digest


def check(args):
    before, before_sha = verify_viewset(args.viewset, expected=args.expect_viewset_sha256, target=args.map)
    response = {"pugc_sha256": before["pugc_sha256"], "viewset_sha256": before_sha, "verified_slots": list(VIEWS),
                "contract_sha256": before["contract_sha256"], "unavailable_views": before["unavailable_views"],
                "visual_quality": "not_rated", "client_collision": "unknown"}
    if args.other is not None:
        after, after_sha = verify_viewset(args.other, expected=args.expect_other_sha256, target=args.other_map)
        if before["contract_sha256"] != after["contract_sha256"]:
            _typed_error("viewset_conditions_mismatch", "The two viewsets do not share identical comparison conditions.",
                         "Capture both revisions using the same locked spec, resources and renderer.", path=args.other)
        response.update(other_viewset_sha256=after_sha, other_pugc_sha256=after["pugc_sha256"],
                        conditions_match=True, other_unavailable_views=after["unavailable_views"])
    elif args.other_map or args.expect_other_sha256:
        raise ValueError("--other-map and --expect-other-sha256 require --other.")
    status = cli.RESOURCE if response["unavailable_views"] or response.get("other_unavailable_views") else 0
    return cli.response(response, exit_code=status)
