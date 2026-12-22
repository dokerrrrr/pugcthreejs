#!/usr/bin/env python3
"""Reproduce exact-match and texture-only failures with real pinned stock geometry.

Temporary GLBs encode stock assets solely as evaluator inputs. They are deleted,
not distributed or imported into PUGC. Keep resulting frames/reports if wanted.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from pugc_toolkit.appearance_io import canonical_sha, fresh_cameras
from pugc_toolkit.appearance_source import load_surface_scene
from pugc_toolkit.appearance_views import compare_scenes
from pugc_toolkit.appearance_views_input import from_native_map, to_cameras


WIDTH, HEIGHT = 420, 300
ORIGIN = (51000., 51000., 1060.)


def evaluator_glb(path, native, origin, *, rotate):
    """Same position/UV streams for both arms, rotating only decoded RGBA atlas pixels."""
    positions = defaultdict(list)
    coords = defaultdict(list)
    for batch in native.batches:
        m = batch.material
        if m.status != "textured" or m.alpha_mode != "OPAQUE" or m.texture is None or batch.uv is None:
            raise ValueError("Control fixture needs fully bound, verified opaque native stock materials")
        if not np.isfinite(batch.uv).all() or np.allclose(batch.uv, 0):
            raise ValueError("Control needs finite nonempty UV evidence")
        positions[m].append(batch.positions_cm)
        coords[m].append(batch.uv)
    blob = bytearray()
    doc = {
        "asset":{"version":"2.0","generator":"Temporary evaluator-only native appearance control"},
        "scene":0,"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],
        "meshes":[{"primitives":[]}], "bufferViews":[],"accessors":[],
        "materials":[],"images":[],"textures":[],"samplers":[{"wrapS":10497,"wrapT":10497,
                                                            "minFilter":9987,"magFilter":9729}],
    }

    def push(data):
        blob.extend(b"\0" * ((-len(blob)) % 4))
        views = doc["bufferViews"]
        offset = len(blob)
        views.append({"buffer":0,"byteOffset":offset,"byteLength":len(data)})
        blob.extend(data)
        return len(views)-1

    def accessor(arr, kind, ndim):
        arr = np.asarray(arr,dtype="<f4").reshape(-1,ndim)
        doc["accessors"].append({"bufferView":push(arr.tobytes()),"componentType":5126,
                                 "count":len(arr),"type":kind,"min":arr.min(0).tolist(),
                                 "max":arr.max(0).tolist()})
        return len(doc["accessors"])-1

    for i, (mat, rows) in enumerate(positions.items()):
        p = (np.concatenate(rows) - np.asarray(origin))/100
        xyz = p[:,:,[0,2,1]]
        xyz[:,:,2] *= -1
        uv = np.concatenate(coords[mat])
        doc["meshes"][0]["primitives"].append({"attributes":{
            "POSITION":accessor(xyz,"VEC3",3),"TEXCOORD_0":accessor(uv,"VEC2",2)},
            "mode":4,"material":i})
    payload_sha = sha256(blob).hexdigest()
    texture_evidence = []
    for i, mat in enumerate(positions):
        a = mat.texture.rgba
        b = np.rot90(a) if rotate else a
        # The transformation permutes complete pixels, not merely marginal channels.
        if rotate and not np.array_equal(np.sum(a, axis=(0,1),dtype=np.uint64),
                                         np.sum(b,axis=(0,1),dtype=np.uint64)):
            raise AssertionError("Rotation changed the decoded RGBA mean")
        saved = BytesIO()
        Image.fromarray(b).save(saved,format="PNG")
        doc["images"].append({"bufferView":push(saved.getvalue()),"mimeType":"image/png"})
        doc["textures"].append({"sampler":0,"source":i})
        doc["materials"].append({"name":mat.label,"alphaMode":"OPAQUE","doubleSided":mat.double_sided,
             "pbrMetallicRoughness":{"baseColorTexture":{"index":i},
                                    "baseColorFactor":mat.factor.tolist(),"metallicFactor":0}})
        texture_evidence.append({
            "slot":mat.label,"native_binding":mat.evidence.get("binding"),
            "stock_texture_sha256":mat.evidence.get("texture_sha256"),
            "arm_image_decoded_rgba_sha256":sha256(np.ascontiguousarray(b)).hexdigest(),
            "arm_rgba_mean":np.mean(b,axis=(0,1)).tolist(),
        })
    blob.extend(b"\0"*((-len(blob))%4))
    doc["buffers"] = [{"byteLength":len(blob)}]
    raw = json.dumps(doc,separators=(",",":")).encode()
    raw += b" "*((-len(raw))%4)
    glb = (struct.pack("<III",0x46546c67,2,28+len(raw)+len(blob))
           +struct.pack("<I4s",len(raw),b"JSON")+raw
           +struct.pack("<I4s",len(blob),b"BIN\0")+blob)
    path.write_bytes(glb)
    return payload_sha, texture_evidence


def _imported_stream_sha(source):
    h = sha256()
    for tri in source.triangles:
        if tri.uv is None:
            raise AssertionError("GLB-roundtripped reference triangle lost its UV")
        h.update(np.asarray(tri.vertices_cm,dtype="<f8").tobytes())
        h.update(np.asarray(tri.uv,dtype="<f8").tobytes())
    return h.hexdigest()


def control(map_path, meshes, textures, out, *, command, origin=ORIGIN):
    n = from_native_map(map_path,meshes=meshes,textures=textures)
    if not n.identity["canonical_mesh_pack"] or not n.identity["canonical_texture_pack"]:
        raise ValueError("Real-stock control requires both canonical packs")
    if len(n.identity["native_object_ids"]) < 2:
        raise ValueError("Use the complete map with two or more distinct real stock object IDs")
    out.mkdir(exist_ok=False)
    arm_data, geometry, loaded = {}, set(), set()
    triangles = sum(len(b.positions_cm) for b in n.batches)
    zero_area, original_area_cm2, omitted_original_area_cm2 = 0, 0., 0.
    origin_arr = np.asarray(origin)
    for batch in n.batches:
        xyz = batch.positions_cm
        area = np.linalg.norm(np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0]),axis=1)/2
        # The positions recover from little-endian GLB float32 metres, then the
        # reference importer snaps game-centimetre positions to 5 decimal places.
        recovered = ((((xyz-origin_arr)/100).astype("<f4").astype(float))*100+origin_arr).round(5)
        degenerate = np.linalg.norm(np.cross(recovered[:,1]-recovered[:,0],
                                          recovered[:,2]-recovered[:,0]),axis=1)<=1e-8
        zero_area += int(degenerate.sum())
        original_area_cm2 += float(area.sum())
        omitted_original_area_cm2 += float(area[degenerate].sum())
    with TemporaryDirectory(prefix="pugc-native-control-") as temp:
        temp = Path(temp)
        camera_path = temp / "cameras.json"
        for arm, change in (("exact",False),("rotated-90-deg",True)):
            source = temp/f"{arm}.glb"
            payload, materials = evaluator_glb(source,n,origin,rotate=change)
            surface = load_surface_scene(source,origin_cm=origin,split=False)
            loaded_sha = _imported_stream_sha(surface)
            geometry.add(payload)
            loaded.add(loaded_sha)
            if not change:
                cams = fresh_cameras(surface,width=WIDTH,height=HEIGHT)
                camera_path.write_text(json.dumps({"resolution":[WIDTH,HEIGHT],"cameras":cams}),encoding="utf-8")
            dest = out/arm
            args = [*command,"--json","appearance","compare",str(source),str(map_path),
                    "--meshes",str(meshes),"--textures",str(textures),
                    "--expect-pair-sha256",n.identity["pair_sha256"],"--origin-cm",*map(str,origin),
                    "--keep-groups","--size",str(WIDTH),str(HEIGHT),"--cameras",str(camera_path),
                    "--require-views","4","--out",str(dest)]
            res = subprocess.run(args,check=False,capture_output=True,text=True)
            if res.returncode:
                raise ValueError(f"{arm} production CLI failed ({res.returncode}): {res.stderr or res.stdout}")
            report = json.loads((dest/"report.json").read_text(encoding="utf-8"))
            if len(surface.triangles) != triangles - zero_area:
                raise AssertionError("Roundtrip discarded more than zero-area faces")
            info = {
                "source_appearance_sha256":surface.evidence["appearance_sha256"],
                "materials":materials, "summary":report["summary"], "views":{},
            }
            for name,v in report["views"].items():
                first = v["within_surface_pattern"][0]
                info["views"][name] = {
                    "reference_framing_unclipped":v["reference"]["completely_framed"],
                    "native_framing_unclipped":v["native"]["completely_framed"],
                    "mesh_iou":v["geometry_only"]["projected_mesh_silhouette_iou"],
                    "depth_median_cm":v["geometry_only"]["median_abs_depth_delta_on_front_overlap_cm"],
                    "support_px":v["base_color_support"]["matched_px"],
                    "support_fraction":v["base_color_support"]["fraction_of_front_candidate_union"],
                    "oklab_mean_distance":v["color"]["mean_oklab_distance"],
                    "within_surface_pixel_scale":first,
                    "reference_albedo_rgba_sha256":v["artifacts"]["reference-albedo"]["decoded_rgba_sha256"],
                    "native_albedo_rgba_sha256":v["artifacts"]["native-albedo"]["decoded_rgba_sha256"],
                    "support_rgba_sha256":v["artifacts"]["support"]["decoded_rgba_sha256"],
                }
            arm_data[arm]=info
        if len(geometry)!=1 or len(loaded)!=1:
            raise AssertionError("Negative control changed geometry or UV")
    checks = {}
    a,b = arm_data["exact"], arm_data["rotated-90-deg"]
    for name,x in a["views"].items():
        y=b["views"][name]
        if x["support_px"] != y["support_px"] or x["support_rgba_sha256"] != y["support_rgba_sha256"]:
            raise AssertionError("Negative control changed registered support")
        if x["native_albedo_rgba_sha256"] != y["native_albedo_rgba_sha256"]:
            raise AssertionError("Native pixels changed despite fixed saved pair and cameras")
        checks[name] = {
            "same_support_pixels":True,
            "same_native_pixels":True,
            "near_identical_positive_oklab_below_0_0001":x["oklab_mean_distance"] < .0001,
            "rotated_atlas_error_at_least_0_003":y["oklab_mean_distance"] > .003,
            "positive_gradient_cosine_above_0_99": (
                x["within_surface_pixel_scale"].get("aligned_signed_gradient_cosine", -1) or -1) > .99,
            "negative_gradient_cosine_below_0_95": (
                y["within_surface_pixel_scale"].get("aligned_signed_gradient_cosine") is not None
                and y["within_surface_pixel_scale"]["aligned_signed_gradient_cosine"] < .95),
        }
    # Also test the direct stock arrays as the exact (no GLB quantization)
    # positive/negative. The public CLI arms above exercise the file boundary.
    camera = to_cameras(cams,WIDTH,HEIGHT)[0]
    changed = {}
    negative_batches = []
    for batch in n.batches:
        m = batch.material
        if m not in changed:
            changed[m] = replace(m,texture=replace(m.texture,rgba=np.rot90(m.texture.rgba)))
        negative_batches.append(replace(batch,material=changed[m]))
    n_negative = replace(n,batches=tuple(negative_batches))
    if not all(a.positions_cm is b.positions_cm and a.uv is b.uv
               for a,b in zip(n.batches,n_negative.batches,strict=True)):
        raise AssertionError("In-memory negative replaced position or UV arrays")
    exact_row = compare_scenes(n,n,cameras=(camera,),width=WIDTH,height=HEIGHT,
                               out_dir=out/"direct-exact")["views"][camera.name]
    altered_row = compare_scenes(n_negative,n,cameras=(camera,),width=WIDTH,height=HEIGHT,
                                 out_dir=out/"direct-rotated")["views"][camera.name]
    direct = {
        "name":camera.name,
        "full_native_triangle_count":triangles,
        "same_position_and_uv_array_objects":True,
        "reference_exact_oklab_mean":exact_row["color"]["mean_oklab_distance"],
        "reference_rotated_oklab_mean":altered_row["color"]["mean_oklab_distance"],
        "matching_albedo_rgba_sha256":exact_row["artifacts"]["native-albedo"]["decoded_rgba_sha256"],
        "exact_reference_equals_native_pixels": (
            exact_row["artifacts"]["reference-albedo"]["decoded_rgba_sha256"]==
            exact_row["artifacts"]["native-albedo"]["decoded_rgba_sha256"]),
        "same_comparison_support_pixels": (
            exact_row["artifacts"]["support"]["decoded_rgba_sha256"]==
            altered_row["artifacts"]["support"]["decoded_rgba_sha256"]),
        "exact_and_rotated_support_px":[r["base_color_support"]["matched_px"] for r in
                                         (exact_row,altered_row)],
    }
    checks["direct-stock-arrays"]={
        "exact_color_distance_zero":direct["reference_exact_oklab_mean"]==0.,
        "altered_oklab_distance_above_0_003":direct["reference_rotated_oklab_mean"]>.003,
        "exact_reference_equals_native_pixels":direct["exact_reference_equals_native_pixels"],
        "same_comparison_support_pixels":direct["same_comparison_support_pixels"],
    }
    summary = {
        "schema":"pugc-appearance-stock-control/1","map_basename":Path(map_path).name,
        "native_inputs":{k:n.identity[k] for k in ("pugc_sha256","receipt_sha256","pair_sha256",
                            "mesh_sha256","texture_sha256","native_object_ids","placements")},
        "native_triangles_per_arm":triangles,
        "reference_roundtrip_triangles_per_arm":triangles-zero_area,
        "faces_collapsing_at_glb_and_reference_game_cm_precision":zero_area,
        "omitted_faces_original_area_cm2":omitted_original_area_cm2,
        "all_original_native_faces_area_cm2":original_area_cm2,
        "same_evaluator_glb_position_uv_buffer_sha256":geometry.pop(),
        "same_imported_game_triangles_and_uv_sha256":loaded.pop(),
        "same_frozen_preview_camera_sha256":canonical_sha(cams),
        "north_basis_and_clip_match_public_editor_camera":True,
        "entry_point":"pugc --json appearance compare",
        "reference_negative":"90 degree rotation of evaluator-only decoded stock atlases; exact pixel permutation, no native map or material override",
        "distribution":"Rebuild GLBs locally; no temporary GLBs/raw native textures delivered.",
        "check_thresholds_scope":"positive/negative control checks, not universal reconstruction criteria",
        "arms":arm_data,"direct_stock_arrays":direct,"checks":checks,
        "pass":all(all(c.values()) for c in checks.values()),
    }
    (out/"control.json").write_text(json.dumps(summary,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    return summary


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("map",type=Path)
    p.add_argument("--meshes",type=Path,required=True)
    p.add_argument("--textures",type=Path,required=True)
    p.add_argument("--origin-cm",type=float,nargs=3,default=ORIGIN)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--pugc",type=Path,help="Use the installed CLI executable instead of the current Python module")
    a=p.parse_args()
    cmd=[str(a.pugc)] if a.pugc else [sys.executable,"-m","pugc_toolkit"]
    summary=control(a.map,a.meshes,a.textures,a.out,command=cmd,origin=a.origin_cm)
    print(json.dumps({"pass":summary["pass"],"checks":summary["checks"]},indent=2))
    return 0 if summary["pass"] else 2


if __name__=="__main__":
    sys.exit(main())
