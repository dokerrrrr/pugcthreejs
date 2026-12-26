"""An agent workflow for evidence-based native finish matching, never a custom mesh/texture injector."""
import json
from pathlib import Path
from . import cli_protocol as cli
from .resources import MESHES, TEXTURES
from .ugc_storage import json_bytes


def add_arguments(p):
    xs=p.add_subparsers(dest="appearance_action",required=True)
    a=xs.add_parser("inspect",help="Extract per-material, UV, PBR-hint and coverage evidence. Unknown is not grey.")
    a.add_argument("--part",help="Show one measured reference role (r00001 etc.).")
    a.add_argument("--offset",type=int,default=0)
    a.add_argument("--limit",type=int,default=16)
    a.add_argument("--out",type=Path,help="NEW .json file for complete evidence including unsummarized roles.")
    v=xs.add_parser("view",help="View actual sampled reference alone, fixed cameras; no fictional native material.")
    r=xs.add_parser("rank",help="Rank static native IDs that pass fit/budget by measured surface appearance.")
    r.add_argument("--part",required=True)
    r.add_argument("--query")
    r.add_argument("--ids",type=int,nargs="+",help="Candidate stock IDs to compare. Unknown IDs are not autoplaced.")
    r.add_argument("--copies",type=int,default=1)
    r.add_argument("--project",type=Path,help="Use actual remaining project budget rather than a per-asset estimate.")
    r.add_argument("--per-prop-weight",type=float)
    r.add_argument("--facing",choices=["+x","-x","+y","-y","+z","-z"])
    r.add_argument("--limit",type=int,default=6)
    f=xs.add_parser("finishes",help="Compare material evidence of named modular pieces; DOES NOT fit an entire part or place anything.")
    f.add_argument("--part",required=True)
    f.add_argument("--ids",type=int,required=True,nargs="+")
    f.add_argument("--copies",type=int,default=1)
    f.add_argument("--project",type=Path)
    f.add_argument("--per-prop-weight",type=float)
    f.add_argument("--facing",choices=["+x","-x","+y","-y","+z","-z"])
    f.add_argument("--limit",type=int,default=6)
    f.add_argument("--native-scale",nargs=3,type=float,default=(1,1,1))
    f.add_argument("--native-yaw-deg",type=float,default=0.)
    i=xs.add_parser("identify",help="Recover a stock-origin group with corresponding full triangles; abstain on foreign/ambiguous shapes.")
    i.add_argument("--part",action="append",required=True,help="Exactly one original group for identity evidence; no executable native pose is returned.")
    i.add_argument("--ids",type=int,nargs="+",help="Optional bounded stock candidate list; never relaxes correspondence.")
    i.add_argument("--geometry-only",action="store_true",help="Use only the pinned mesh archive. Equal-shape finish alternatives remain ambiguous.")
    i.add_argument("--max-vertex-error-cm",type=float,default=.02,help="Whole corresponding-vertex residual tolerance in cm.")
    i.add_argument("--out",type=Path,help="New .json file for the complete candidate and support evidence.")
    photo=xs.add_parser("board",help="Compare a photo/screenshot to a real native preview qualitatively. No inferred 3D or score.")
    photo.add_argument("source",type=Path)
    photo.add_argument("pugc",type=Path)
    photo.add_argument("--out",type=Path,required=True)
    photo.add_argument("--size",nargs=2,type=int,default=(640,448),metavar=("W","H"))
    photo.add_argument("--camera-file",type=Path,help="Optional explicit native camera pose in game cm; otherwise fitted only to native objects.")
    photo.add_argument("--chromium",type=Path)
    photo.add_argument("--base-level",type=Path)
    photo.add_argument("--expect-pair-sha256")
    c=xs.add_parser("compare",help="Measure spatial color, multiscale pattern, surface support and geometry on a saved whole map.")
    c.add_argument("--depth-tolerance-cm",type=float,default=35.)
    c.add_argument("--normal-tolerance-deg",type=float,default=40.)
    c.add_argument("--min-supported-px",type=int,default=32)
    c.add_argument("--min-support-fraction",type=float,default=.25)
    c.add_argument("--require-views",type=int,default=0,help="Fail if fewer complete views have enough registered color support. Not an appearance score.")
    t=xs.add_parser("tradeoff",help="Compare two saved alternatives on exactly the same known reference pixels, separately from geometry.")
    t.add_argument("--depth-tolerance-cm",type=float,default=45.)
    t.add_argument("--normal-tolerance-deg",type=float,default=28.)
    t.add_argument("--expect-before-pair-sha256")
    t.add_argument("--expect-after-pair-sha256")
    t.add_argument("--out",type=Path,help="New .json file for complete per-view numbers.")
    b=xs.add_parser("preview",help="Real Three.js/WebGL shaded reference and native, signed cameras, optional island.")
    b.add_argument("--chromium",type=Path)
    b.add_argument("--base-level",type=Path,help="Include the verified native island in both frames; default isolates project objects.")
    b.add_argument("--style",choices=("material-check","diagnostic","presentation"),default="material-check")
    b.add_argument("--render-profile",type=Path,help="Shared light/exposure settings JSON, not inferred from input screenshots.")
    for cmd in (a,v,r,f,i,c,b,t):
        cmd.add_argument("source",type=Path,help="Original reference file. Appearance resources never become game assets.")
        cmd.add_argument("--bundle-root",type=Path,help="Explicit approved local root for buffers/images/MTLs. Embedded GLB needs none.")
        cmd.add_argument("--texture-file",nargs=2,metavar=("RESOURCE","LOCAL_PATH"),action="append",default=[])
        cmd.add_argument("--mtl",type=Path,help="Explicit local Wavefront material library.")
        cmd.add_argument("--obj-color-space",choices=("srgb","linear"),help="Convention for numeric OBJ/MTL Kd; otherwise unresolved.")
        cmd.add_argument("--unit-cm",type=float)
        cmd.add_argument("--up",choices=("X","Y","Z"))
        cmd.add_argument("--source-origin",nargs=3,type=float,default=(0,0,0))
        cmd.add_argument("--origin-cm",nargs=3,type=float,default=(0,0,0))
        cmd.add_argument("--yaw-deg",type=float,default=0)
        cmd.add_argument("--mirror-x",action="store_true")
        cmd.add_argument("--keep-groups",action="store_true")
        cmd.add_argument("--expect-geometry-sha256",help="Require the exact normalized geometry from reference import.")
    i.set_defaults(keep_groups=True)
    for cmd in (c,b):
        cmd.add_argument("pugc",type=Path,help="Saved .pugc with its matching sidecar.")
        cmd.add_argument("--expect-pair-sha256",help="Refuse a different binary or companion.")
    t.add_argument("before",type=Path,help="Baseline .pugc with its saved companion.")
    t.add_argument("after",type=Path,help="Alternative .pugc with its saved companion.")
    for cmd in (v,c,b):
        cmd.add_argument("--out",required=True,type=Path,help="New directory, never an existing output or source.")
    for cmd in (v,c,b,t):
        cmd.add_argument("--size",nargs=2,type=int,default=(480,360),metavar=("W","H"))
        cmd.add_argument("--cameras",type=Path,help="Frozen list of {name,eye_cm,target_cm,ortho_height_cm} in game XYZ/cm.")
    for cmd in (r,f,i,c,b,t,photo):
        cmd.add_argument("--meshes",type=Path,default=MESHES)
        cmd.add_argument("--textures",type=Path,default=TEXTURES)
        if cmd is not i:
            cmd.add_argument("--bindings",type=Path,help="Optional explicit reviewed native material binding decision.")


def reference_from_args(args):
    from .appearance_source import load_surface_scene
    pairs=dict(args.texture_file)
    if len(pairs)!=len(args.texture_file):
        raise ValueError("Duplicate external texture resource alias.")
    s=load_surface_scene(args.source,bundle_root=args.bundle_root,texture_files=pairs or None,
        material_file=args.mtl,obj_color_space=args.obj_color_space,units_cm=args.unit_cm,up_axis=args.up,
        source_origin=args.source_origin,origin_cm=args.origin_cm,yaw_deg=args.yaw_deg,
        mirror_x=args.mirror_x,split=not args.keep_groups)
    if args.expect_geometry_sha256 is not None and args.expect_geometry_sha256 != s.geometry_sha256:
        raise ValueError("Normalized reference differs: inspect units, source pivot, yaw, reflection, materials and split mode.")
    return s


def _view(src,cams,w,h,out):
    from PIL import Image
    from .appearance_views_input import from_surface,to_cameras
    from .appearance_views_render import preview_rgb,raster
    from .appearance_io import canonical_sha
    from .resources import file_sha256
    scene=from_surface(src)
    views=[]
    samplers={}
    for cam in to_cameras(cams,w,h):
        frame=raster(scene,cam,w,h,samplers=samplers)
        path=out/(cam.name+".png")
        Image.fromarray(preview_rgb(frame)).save(path)
        views.append({"name":cam.name,"file":path.name,"sha256":file_sha256(path),"framing":frame.framing})
    data={"schema":"pugc.appearance.reference-views/1","method":"unlit base-color; unknown pixels hatched; not a game screenshot",
          "geometry_sha256":src.geometry_sha256,"appearance_sha256":src.evidence["appearance_sha256"],"size":[w,h],
          "cameras":cams,"cameras_sha256":canonical_sha(cams),"views":views}
    (out/"reference.json").write_bytes(json_bytes(data))
    return data


def _new_json(path,value):
    from .ugc_storage import atomic_write,lock_outputs,output_paths
    if path.is_symlink() or path.suffix.lower()!=".json":
        raise ValueError("Choose a new .json output.")
    dest,=output_paths([path])
    with lock_outputs((dest,)):
        if dest.exists():
            raise ValueError("Refusing to replace an existing report or source.")
        atomic_write(dest,json_bytes(value))


def run(args):
    action=args.appearance_action
    try:
        from .appearance_io import fresh_cameras,fresh_directory,native_pair
        s=None if action=="board" else reference_from_args(args)
        artifacts={}
        findings=[]
        if action=="board":
            from .appearance_board import capture_board
            with fresh_directory(args.out) as out:
                data=capture_board(args.source,args.pugc,meshes=args.meshes,textures=args.textures,bindings=args.bindings,out_dir=out,
                    width=args.size[0],height=args.size[1],camera_path=args.camera_file,island=args.base_level,chromium=args.chromium,
                    expected_pair=args.expect_pair_sha256)
            artifacts={"board":args.out/"board.png","native_frame":args.out/"native.png","report":args.out/"board.json"}
        elif action=="tradeoff":
            from .appearance_tradeoff import compare_alternatives
            width,height=args.size
            cameras=fresh_cameras(s,args.cameras,width=width,height=height)
            before=native_pair(args.before,args.expect_before_pair_sha256)
            after=native_pair(args.after,args.expect_after_pair_sha256)
            data=compare_alternatives(s,args.before,args.after,meshes=args.meshes,textures=args.textures,
                bindings=args.bindings,cameras=cameras,width=width,height=height,depth_tolerance_cm=args.depth_tolerance_cm,
                normal_tolerance_deg=args.normal_tolerance_deg,expected_before=before["pair_sha256"],expected_after=after["pair_sha256"])
            if native_pair(args.before)!=before or native_pair(args.after)!=after:
                raise ValueError("A native pair changed during the comparison; no report published.")
            if args.out:
                _new_json(args.out,data);artifacts["same_pixel_comparison"]=args.out
        elif action=="identify":
            from .appearance_identify import identify_stock_scene
            data=identify_stock_scene(s,meshes=args.meshes,textures=None if args.geometry_only else args.textures,
                        role_keys=args.part,candidate_ids=args.ids,max_vertex_error_cm=args.max_vertex_error_cm)
            if args.out:
                _new_json(args.out,data);artifacts["stock_correspondence"]=args.out
        elif action=="finishes":
            from .appearance_palette import compare_piece_finishes
            data=compare_piece_finishes(s,args.part,meshes=args.meshes,textures=args.textures,bindings=args.bindings,
                object_ids=args.ids,limit=args.limit,per_prop_weight=args.per_prop_weight,project=args.project,copies=args.copies,
                facing=args.facing,native_scale=tuple(args.native_scale),native_yaw_deg=args.native_yaw_deg)
        elif action=="inspect":
            evidence=s.evidence
            roles=list(evidence["roles"].items())
            if args.offset<0 or not 1<=args.limit<=200:
                raise ValueError("Use a nonnegative offset and limit 1..200.")
            if args.part:
                if args.part not in evidence["roles"]: raise ValueError("Unknown reference part.")
                roles=[(args.part,evidence["roles"][args.part])]
            data={**evidence,"roles":dict(roles[args.offset:args.offset+args.limit]),"role_count":len(roles),
                  "next_offset":args.offset+args.limit if args.offset+args.limit<len(roles) else None}
            if args.out:
                _new_json(args.out,evidence); artifacts["full_reference_appearance"]=args.out
        elif action=="rank":
            from .appearance_palette import rank_reference
            data=rank_reference(s,args.part,meshes=args.meshes,textures=args.textures,bindings=args.bindings,
                                object_ids=args.ids,query=args.query,limit=args.limit,per_prop_weight=args.per_prop_weight,
                                project=args.project,copies=args.copies,facing=args.facing)
        else:
            width,height=args.size
            cameras=fresh_cameras(s,args.cameras,width=width,height=height)
            if action in ("preview","compare"):
                identity=native_pair(args.pugc,args.expect_pair_sha256)
            with fresh_directory(args.out) as out:
                if action=="view":
                    data=_view(s,cameras,width,height,out); file="reference.json"
                elif action=="compare":
                    from .appearance_views_input import compare_native
                    if not 0<=args.require_views<=len(cameras): raise ValueError("--require-views exceeds available fixed cameras.")
                    data=compare_native(s,args.pugc,meshes=args.meshes,textures=args.textures,bindings=args.bindings,
                          expected_pair=identity["pair_sha256"],cameras=cameras,width=width,height=height,out_dir=out,
                          depth_tolerance_cm=args.depth_tolerance_cm,normal_tolerance_deg=args.normal_tolerance_deg,
                          min_shared_px=args.min_supported_px,min_support_fraction=args.min_support_fraction)
                    file="report.json"
                    n=sum(x["status"]=="measured_on_common_visible_support" for x in data["views"].values())
                    if n<args.require_views:
                        findings=[cli.diagnostic("appearance_support_gate_failed",f"{n} complete comparable views; {args.require_views} required.",
                          "Inspect silhouettes, depth, missing UV/texture evidence and framing; do not treat unknown pixels as matches.")]
                else:
                    from .appearance_browser import capture_pair
                    profile=None
                    if args.render_profile:
                        if args.render_profile.stat().st_size>65536: raise ValueError("Light profile exceeds 64 KiB.")
                        profile=json.loads(args.render_profile.read_bytes())
                    data=capture_pair(s,args.pugc,meshes=args.meshes,textures=args.textures,bindings=args.bindings,
                          cameras=cameras,width=width,height=height,out_dir=out,island=args.base_level,
                          chromium=args.chromium,style=args.style,profile=profile);file="browser.json"
                if action in ("preview","compare") and native_pair(args.pugc)!=identity:
                    raise ValueError("Native pair changed during the measurement; no capture published.")
            artifacts={"report":args.out/file,"directory":args.out}
        result=cli.response(data,artifacts=artifacts,diagnostics=findings,exit_code=cli.FINDINGS if findings else 0)
    except ModuleNotFoundError as exc:
        result=cli.from_error(cli.CliError(cli.RESOURCE,"appearance_dependency_missing",str(exc),
                              "Install the wheel with [geometry], or [render] for a Chromium preview."))
    except cli.INPUT_ERRORS as exc:
        result=cli.from_error(exc,code="appearance_invalid")
    if args.json:
        return result
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return result["exit_code"]


def _finish_brief(row, keys):
    comp=row.get("appearance_comparison",{})
    # Direction and scale can oppose the palette ordering. Keep them visible to
    # the author even in compact mode; absent measurements must remain null.
    return {**{k:row.get(k) for k in keys},
            "palette_loss":comp.get("palette_loss"),"detail_loss":comp.get("detail_loss"),
            "directional_loss":comp.get("directional_detail_loss"),
            "measured_lags_cm":[lag["lag_cm"] for lag in comp.get("matched_detail_lags",[])],
            "known_area":row.get("finish",{}).get("supported_area_fraction"),
            **({"unavailable_reason":comp["reason"]} if comp.get("reason") else {})}


def agent_data(d):
    """A small action-oriented view; complete measurements always remain in the report."""
    if d.get("schema")=="pugc-appearance-tradeoff/1":
        return {"summary":d["summary"],"views":{n:{"status":r["status"],"common_support":r["common_support"],
            "before_iou":r["before"]["geometry_only"]["projected_mesh_silhouette_iou"],
            "after_iou":r["after"]["geometry_only"]["projected_mesh_silhouette_iou"],"color":r["color"]}
            for n,r in d["views"].items()},"note":"Only identical reference pixels. Lost or hidden area is not credited. Check full visual/geometry reports."}
    if "roles" in d and "schema" in d and "identify" in d["schema"]:
        return {"scope":d["scope"],"stock_ids_considered":d["stock_ids_considered"],"roles":{name:{"status":r["status"],"reason":r.get("reason"),
            "geometry_matches":r.get("geometry_match_count"),"selected":r.get("selected")}
            for name,r in d["roles"].items()},"note":"Ordered stock-origin mesh correspondence only. Confirm openings, whole map, budget and receipt."}
    if d.get("schema")=="pugc.appearance.image-board/1":
        return {k:d[k] for k in ("method","pair_sha256","source_sha256","camera_source","similarity_score","observation_prompts")}
    if d.get("schema")=="pugc.appearance-finishes/1":
        return {"status":d["status"],"part":d["part_id"],"geometry_scope":d.get("geometry_scope"),
                "native_test_pose":d.get("native_test_pose"),"candidates":[_finish_brief(r,(
                "objectId","name","appearance_score","weight","recommendation","budget")) for r in d["candidates"]],
                "note":"Finish only; check size, repetition, all geometry constraints and allocated whole-project cost separately."}
    if d.get("schema")=="pugc.appearance-rank/1":
        return {"status":d["status"],"part":d["part_id"],"facing":d["facing"],"eligibility":{
            k:d["eligibility"].get(k) for k in ("geometry_candidate_pool","shortlisted_geometry_count",
            "observed_appearance_candidate_count","remaining_budget")},
            "candidates":[_finish_brief(r,("objectId","name","geometry_score","appearance_score","recommendation",
                          "comparison_orientation","weight")) for r in d["candidates"]],"notes":d["limitations"][:2]}
    if "coverage" in d and "roles" in d:
        return {k:d.get(k) for k in ("geometry_sha256","appearance_sha256","triangle_count","coverage","role_count","roles","next_offset","notes")}
    if "views" in d and isinstance(d["views"],dict):
        return {"summary":d.get("summary"),"views":{n:{"status":r["status"],"silhouette_iou":r["geometry_only"]["projected_mesh_silhouette_iou"],
           "color_support":r["base_color_support"]["fraction_of_front_candidate_union"],"color":r["color"]} for n,r in d["views"].items()},
           "note":"Open report.json for region errors, contrast, orientation, physical scales, heatmaps and limitations; not a client test."}
    if "views" in d:
        return {k:d.get(k) for k in ("method","size","cameras_sha256","reference_coverage","native_materials") if k in d} | {
          "views":[r["name"] for r in d["views"]]}
    return d

