"""User/agent entry point for static geometry references, not a mesh-to-PUGC codec."""

import json
from pathlib import Path
from . import cli_protocol as cli
from .resources import MESHES
from .ugc_storage import atomic_write, output_paths


def add_arguments(p):
    actions = p.add_subparsers(dest="ref_action", required=True)
    imp = actions.add_parser(
        "import", help="Import local static triangles as a separate measured reference."
    )
    imp.add_argument(
        "--mtl",
        type=Path,
        help="Explicit OBJ MTL for diffuse RGB hints; never resolves texture files.",
    )
    imp.add_argument("--model",nargs=2,action="append",default=[],metavar=("SOURCE_LABEL","LOCAL_FILE"),
        help="Explicit model-local Z-up Source-unit OBJ/STL geometry or MDL bounds for an external VMF/VBSP placement; repeat as needed.")
    imp.add_argument(
        "--packed-model", metavar="SOURCE_MDL_LABEL", action="append", default=[],
        help=("Opt in to actual packed static render triangles of the exact models/...mdl label (VBSP21 only; "
              "repeat up to 12). Uses compiled placements; private reference only, not a collision mesh or PUGC asset."),
    )
    imp.add_argument("--packed-roi", nargs=6, type=float, metavar=("MINX","MINY","MINZ","MAXX","MAXY","MAXZ"),
        help="Automatically select actual packed static meshes overlapping these aligned game-centimeter bounds (VBSP21, private reference only).")
    imp.add_argument("--packed-roi-context-cm", type=float,
        help="Expand packed ROI by this context on every side (default 250 cm, maximum 1500).")
    imp.add_argument("--packed-roi-preset",choices=("standard","expanded","creator","creator-views"),
        help="Bounded model import: standard 24 labels / 120k tris / 24 MiB; expanded 48 labels / 180k tris / 36 MiB; creator 120 labels / 280k tris / 72 MiB.")
    imp.add_argument("source", type=Path)
    imp.add_argument("--out", type=Path, required=True)
    imp.add_argument(
        "--unit-cm",
        type=float,
        help="Centimeters per source unit; compulsory if the file does not declare units.",
    )
    imp.add_argument(
        "--up",
        choices=("X", "Y", "Z"),
        help="Source up-axis; compulsory when not declared.",
    )
    imp.add_argument(
        "--origin-cm", nargs=3, type=float, default=(0, 0, 0), metavar=("X", "Y", "Z")
    )
    imp.add_argument(
        "--source-origin",
        nargs=3,
        type=float,
        default=(0, 0, 0),
        help="Source pivot, BEFORE units and basis conversion.",
    )
    imp.add_argument("--yaw-deg", type=float, default=0)
    imp.add_argument("--mirror-x", action="store_true")
    imp.add_argument(
        "--keep-groups",
        action="store_true",
        help="Do not split each material group into edge-connected islands.",
    )
    from .visual_args import add as add_visual_author
    add_visual_author(actions)
    from .sector_survey_args import add_arguments as add_sector_survey
    add_sector_survey(actions.add_parser("sector-survey",help="Measure the full playable survey from a local NAV or explicit navigable mesh surfaces."))
    cams=actions.add_parser("sector-cameras",help="Freeze editable source-only player cameras before comparing saved sectors. No map or model author used.")
    cams.add_argument("reference",type=Path);cams.add_argument("survey",type=Path);cams.add_argument("--out",type=Path,required=True)
    cams.add_argument("--positions",type=int,default=4);cams.add_argument("--directions",type=int,default=2);cams.add_argument("--seed",type=int,default=0)
    vis=actions.add_parser("sector-visual-review",help="Review absolute and NEW connected screen defects on actual saved meshes; fixes elsewhere never cancel a new hole.")
    for key in ("reference","spec","baseline","candidate"):vis.add_argument(key,type=Path)
    vis.add_argument("--baseline-pair",required=True);vis.add_argument("--candidate-pair",required=True);vis.add_argument("--min-region-px",type=int,default=6)
    vis.add_argument("--meshes",type=Path,default=MESHES);vis.add_argument("--out",type=Path,required=True)
    quick=actions.add_parser("sector-draft",help="OPTIONAL geometric draft, not a high-fidelity visual remake. For quality start with visual-start, compare actual whole-scene alternatives and iterate.")
    quick.add_argument("source",type=Path);quick.add_argument("--out",type=Path,required=True)
    quick.add_argument("--nav",type=Path);quick.add_argument("--place",action="append",help="Exact NAV place name; repeat for adjoining named spaces.")
    quick.add_argument("--region",nargs=6,type=float);quick.add_argument("--padding-cm",type=float,default=140.);quick.add_argument("--landmarks",type=Path)
    quick.add_argument("--allow-nominal-landmarks",action="store_true",help="Explicitly elect supplied nominal proxy dimensions marked as unverified; default keeps them out rather than forcing guessed boxes.")
    quick.add_argument("--walkable-selection",type=Path);quick.add_argument("--floor-part",action="append",default=[])
    quick.add_argument("--unit-cm",type=float);quick.add_argument("--up",choices=("X","Y","Z"))
    quick.add_argument("--origin-cm",nargs=3,type=float,default=(51000.,51000.,1600.));quick.add_argument("--source-origin",nargs=3,type=float,default=(0.,0.,0.));quick.add_argument("--yaw-deg",type=float,default=0.);quick.add_argument("--mirror-x",action="store_true")
    quick.add_argument("--budget",type=int,default=3000);quick.add_argument("--reserve",type=int,default=90);quick.add_argument("--limit",type=int,help="Elective LOCAL maximum, never overriding the whole map's smaller allocation.")
    quick.add_argument("--chromium",type=Path,help="Local Chromium executable for reproducible textured same-camera previews. Never downloads a browser.")
    quick.add_argument("--no-preview",action="store_true",help="Skip native textured previews; registered geometric sheets are still produced.")
    quick.add_argument("--outside-allocation",type=int,help="For a new layout with an explicit owner's division, reserve this many of the global objects for everything outside. Do not borrow unused exterior slots. The local --limit remains a separate ceiling.")
    quick.add_argument("--visible-boundaries",action="store_true",help="Also test an elective same-budget variant with source-confirmed nearby boundary facades. Never charge distant or already-funded exterior.")
    quick.add_argument("--confirm-landmark-type",action="append",default=[],metavar="TYPE:HEIGHT_CM",help="Creator confirms a known source type, e.g. palm:650. Height is the approximate native analogue height, NOT exact original dimensions.")
    quick.add_argument("--reference-photo",action="append",default=[],type=Path,help="Local original photo for the private selectable element board and, where elected, an author-confirmed landmark type. Never redistributed.")
    quick.add_argument("--with-context",action="store_true",help="Also compose the already budgeted exterior for wide views. Does not expand the elected sector cap.")
    quick.add_argument("--name");quick.add_argument("--meshes",type=Path,default=MESHES)
    from .resources import TEXTURES
    quick.add_argument("--textures",type=Path,default=TEXTURES);quick.add_argument("--finish-evidence",type=Path);quick.add_argument("--bundle-root",type=Path)
    quick.add_argument("--mtl",type=Path);quick.add_argument("--obj-color-space",choices=("linear","srgb"));quick.add_argument("--seed",type=int,default=41)
    from .sector_refine_args import add_parser as add_refinement
    add_refinement(actions)
    eco=actions.add_parser("sector-economy",help="Coalesce straight walls without closing an exposed opening. Optional paired closed-solid certificates allow hidden extensions.")
    for field in ("plan","reference","survey","draft"):eco.add_argument(field,type=Path)
    eco.add_argument("--base",required=True,type=Path,help="Same empty base used to compose this exact, unmodified automatic draft.")
    eco.add_argument("--meshes",type=Path,default=MESHES)
    eco.add_argument("--opaque-materials",type=Path,help="Optional evidence for both source material IDs and retained target stock IDs known to be opaque.")
    eco.add_argument("--out",type=Path,required=True)
    from .pair_identity import add_expected_pair_argument
    add_expected_pair_argument(eco)
    gate=actions.add_parser("sector-review",help="Compare two exact saved sector drafts from actual playable ground in all directions; never trade lost walls for better floors.")
    for field in ("reference","survey","plan","baseline","candidate"):gate.add_argument(field,type=Path)
    gate.add_argument("--baseline-pair",required=True);gate.add_argument("--candidate-pair",required=True)
    gate.add_argument("--base",type=Path,help="Original compose BASE.json; verified existing records can use the preallocated reserve, never the sector cap.")
    gate.add_argument("--expected-base-sha256",help="Exact base_sha256 from the original compose recipe, required with --base.")
    gate.add_argument("--meshes",type=Path,default=MESHES);gate.add_argument("--out",type=Path,required=True)
    planner=actions.add_parser("sector-plan",help="Carve a fair sector cap from a measured full-map reference and playable survey.")
    planner.add_argument("reference",type=Path)
    planner.add_argument("survey",type=Path)
    planner.add_argument("--budget",type=int,default=3000)
    planner.add_argument("--reserve",type=int,default=90)
    planner.add_argument("--out",type=Path,required=True)
    planner.add_argument("--retain-context",action="store_true",help="Also retain already-budgeted exterior placements for an optional whole-context preview; does not expand the sector cap.")
    build=actions.add_parser("sector-recipe",help="Convert a budgeted sector proposal to a pivot-correct native compose recipe.")
    build.add_argument("plan",type=Path)
    build.add_argument("base",type=Path)
    build.add_argument("--meshes",type=Path,default=MESHES)
    build.add_argument("--overrides",type=Path)
    build.add_argument("--match-native-finishes",action="store_true",help="Rank measured textured OUTER stock faces after fit; sources of weak appearance evidence stay explicit.")
    build.add_argument("--textures",type=Path);build.add_argument("--finish-evidence",type=Path,help="Optional local explicit material photo windows or measured sRGB observations.")
    build.add_argument("--out",type=Path,required=True)
    cov=actions.add_parser("surface-cover",help="Find a small overlapping stock-panel layout inside a measured flat outline with explicit real doors/windows.")
    cov.add_argument("outline",type=Path);cov.add_argument("--out",type=Path,required=True)
    world=actions.add_parser("sector-context",help="Compose a whole-context preview from an untouched retained exterior and a bounded exact-seam local recipe.")
    for name in ("world","base","sector_recipe"):world.add_argument(name,type=Path)
    world.add_argument("--meshes",type=Path,default=MESHES);world.add_argument("--out",type=Path,required=True)
    from .sector_audit_args import add_arguments as add_sector_audit
    add_sector_audit(actions.add_parser("sector-audit",help="Audit actual saved native surfaces, covers, walls and open spaces inside a sector."))
    show = actions.add_parser(
        "show",
        help="Page measured parts; inspect true oriented sizes, bounds relationships and materials.",
    )
    show.add_argument("reference", type=Path)
    show.add_argument("--part")
    show.add_argument(
        "--region",
        nargs=6,
        type=float,
        help="Intersecting AABBs: game min XYZ, max XYZ in cm.",
    )
    show.add_argument("--offset", type=int, default=0)
    show.add_argument("--limit", type=int, default=12)
    probe = actions.add_parser(
        "probe", help="Intersect an axis-aligned line with actual reference triangles."
    )
    probe.add_argument("reference", type=Path)
    probe.add_argument("--axis", choices=list("XYZ"), default="Z")
    probe.add_argument(
        "--at",
        type=float,
        required=True,
        nargs=2,
        help="The two OTHER coordinates in XYZ order, cm.",
    )
    sec = actions.add_parser(
        "section",
        help="Cut real triangles into metric paths, including openings and curved contours.",
    )
    sec.add_argument("reference", type=Path)
    sec.add_argument("--axis", choices=list("XYZ"), default="Z")
    sec.add_argument("--at-cm", type=float, required=True)
    sec.add_argument("--part")
    sec.add_argument("--simplify-cm", type=float, default=0.05)
    sec.add_argument("--offset", type=int, default=0)
    sec.add_argument("--limit", type=int, default=8)
    sec.add_argument(
        "--max-points",
        type=int,
        default=24,
        help="Per contour in terminal output; full JSON can be saved.",
    )
    sec.add_argument(
        "--out", type=Path, help="Optional JSON with every complete contour."
    )
    terrain = actions.add_parser(
        "site",
        help="Check a declared floor elevation against the actual island beneath the reference footprint.",
    )
    terrain.add_argument("reference", type=Path)
    terrain.add_argument("--floor-cm", type=float, required=True)
    terrain.add_argument("--part", action="append", default=[])
    terrain.add_argument("--step-cm", type=float, default=150)
    terrain.add_argument(
        "--base-level", type=Path, help="Local native island GLB; never downloads."
    )
    witness = actions.add_parser(
        "witness",
        help="Compare declared surface and empty-space rays on reference and saved stock geometry.",
    )
    witness.add_argument("reference", type=Path)
    witness.add_argument("pugc", type=Path)
    witness.add_argument("checks", type=Path)
    witness.add_argument("--meshes", type=Path, default=MESHES)
    fit = actions.add_parser(
        "fit",
        help="Propose native static assets, transforms and measured tradeoffs for a source part.",
    )
    fit.add_argument("reference", type=Path)
    fit.add_argument("--part", required=True)
    fit.add_argument("--meshes", type=Path, default=MESHES)
    fit.add_argument("--query")
    fit.add_argument(
        "--ids",
        type=int,
        nargs="+",
        help="Explicit candidate object IDs (e.g. a reviewed palette).",
    )
    fit.add_argument("--limit", type=int, default=4)
    view = actions.add_parser(
        "view",
        help="Render four orthographic views of the real input triangles (false-color).",
    )
    view.add_argument("reference", type=Path)
    view.add_argument("--out", type=Path, required=True)
    view.add_argument("--size", type=int, default=256)
    comp = actions.add_parser(
        "compare",
        help="Compare against the saved native map/sidecar from fixed, common cameras.",
    )
    comp.add_argument("reference", type=Path)
    comp.add_argument("pugc", type=Path)
    comp.add_argument("--meshes", type=Path, default=MESHES)
    comp.add_argument("--assembly")
    comp.add_argument("--out", type=Path, help="Optional diagnostic sheet, PNG.")
    comp.add_argument("--size", type=int, default=256)
    comp.add_argument("--tolerance-cm", type=float, default=35)
    comp.add_argument("--min-iou", type=float)
    comp.add_argument("--min-close", type=float)
    img = actions.add_parser(
        "image",
        help="Inspect a local plan/screenshot; tie calibrated plan pixels to game XY.",
    )
    img.add_argument("source", type=Path)
    img.add_argument("--kind", choices=["plan", "screenshot"], required=True)
    img.add_argument("--reference", type=Path)
    img.add_argument(
        "--tie",
        type=float,
        nargs=4,
        action="append",
        default=[],
        metavar=("U", "V", "XCM", "YCM"),
    )
    img.add_argument("--pixel", type=float, nargs=2, action="append", default=[])
    img.add_argument("--mirror-x", action="store_true")
    img.add_argument(
        "--out",
        type=Path,
        help="Optional measured image companion JSON; does not create geometry.",
    )


def run(args, sub):
    from . import refscene

    action = args.ref_action
    artifacts = {}
    code = 0
    try:
        if action == "import":
            model_files=dict(args.model)
            if len(model_files)!=len(args.model): raise ValueError("Duplicate model label.")
            protected = (args.source, args.mtl, *map(Path,model_files.values()))
            if args.out.exists():
                # Do not clobber source buffers, textures, game maps, LFS packs or other user files.
                try:
                    refscene.read_ref(args.out)
                except (ValueError, OSError, UnicodeError) as exc:
                    raise ValueError(
                        "Existing import destination is not a reference IR. Choose a new .ref.json or .ref.json.gz."
                    ) from exc
            if args.out.suffix not in (".json", ".gz"):
                raise ValueError("Reference output must be .json or .json.gz.")
            ref = refscene.build(
                args.source,
                units_cm=args.unit_cm,
                up_axis=args.up,
                source_origin=args.source_origin,
                origin_cm=args.origin_cm,
                yaw_deg=args.yaw_deg,
                mirror_x=args.mirror_x,
                split=not args.keep_groups,
                material_file=args.mtl,model_files=model_files,
                packed_models=args.packed_model,
                packed_roi=args.packed_roi, packed_roi_context_cm=args.packed_roi_context_cm,
                packed_roi_preset=args.packed_roi_preset,
            )
            refscene.write_ref(ref, args.out, inputs=protected)
            data = refscene.summary(ref)
            if args.packed_model:
                data["packed_model_selection"] = ref["level_evidence"]["packed_model_selection"]
            if args.packed_roi is not None:
                data["packed_roi_selection"] = ref["level_evidence"]["packed_roi_selection"]
            artifacts = {"reference": args.out}
        elif action=="sector-survey":
            from .sector_survey import run as make_survey
            data=make_survey(args);artifacts={"sector-survey":args.out}
        elif action=="sector-economy":
            from .sector_economy import run as economize
            data=economize(args);artifacts={action:args.out}
        elif action=="sector-refine":
            from .sector_refine import refine
            if args.out.suffix.lower()!=".json" or args.out.exists():raise ValueError("Choose a new .json output; existing files are never replaced.")
            (dest,)=output_paths([args.out],inputs=[args.plan,args.reference,args.survey,args.base_reference,args.solid_source])
            full=refine(json.loads(args.plan.read_text(encoding="utf8")),refscene.read_ref(args.reference),json.loads(args.survey.read_text(encoding="utf8")),
                        core=refscene.read_ref(args.base_reference) if args.base_reference else None,max_eyes=args.eyes,continuous=args.continuous_surfaces,solid_backings=args.solid_backings,solid_source=args.solid_source,structural_spans=args.structural_spans)
            atomic_write(dest,refscene.encoded(full));data={k:v for k,v in full["refinement"].items() if not k.endswith("_ids")};artifacts={action:dest}
        elif action in ("sector-plan","sector-recipe"):
            if args.out.suffix.lower()!=".json" or args.out.exists():
                raise ValueError("Choose a new .json output; existing files are never replaced.")
            if action=="sector-plan":
                from .sector_plan import plan
                (dest,)=output_paths([args.out],inputs=[args.reference,args.survey])
                full=plan(refscene.read_ref(args.reference),json.loads(args.survey.read_text(encoding="utf8")),budget=args.budget,reserve=args.reserve,retain_context=args.retain_context)
                data={k:v for k,v in full.items() if k not in ("items","outside_context")}
            else:
                from .sector_recipe import recipe
                (dest,)=output_paths([args.out],inputs=[args.plan,args.base,args.meshes,args.overrides,args.textures,args.finish_evidence])
                plan_data=json.loads(args.plan.read_bytes());over=json.loads(args.overrides.read_bytes()) if args.overrides else None
                if args.match_native_finishes:
                    from .sector_finishes import Match,explicit
                    from .appearance_palette import NativeAppearance
                    from .resources import TEXTURES
                    hints=dict(plan_data.get("source_finish_hints",{}));explicit(args.finish_evidence,hints)
                    with NativeAppearance(args.meshes,args.textures or TEXTURES) as na:
                        full,data=recipe(plan_data,args.base,args.meshes,over,finish=Match(na,hints))
                else:
                    if args.finish_evidence or args.textures:raise ValueError("Select --match-native-finishes before supplying finish evidence or texture archives.")
                    full,data=recipe(plan_data,args.base,args.meshes,over)
            atomic_write(dest,refscene.encoded(full))
            artifacts={action:dest}
        elif action=="sector-visual-review":
            from .sector_visual_compare import run as visual_review
            data=visual_review(args);artifacts={action:args.out}
        elif action=="visual-start":
            from .visual_author import start
            data=start(args);artifacts={action:args.out/"START-HERE.html","original-views":args.out/"images"/"CONTACT.jpg"}
        elif action=="visual-pick":
            from .visual_author import pick
            data=pick(args)
        elif action=="visual-match":
            from .visual_match import run as visual_match
            data=visual_match(args);artifacts={action:args.out/"MATCH.html","measurements":args.out/"MATCH.json"}
        elif action=="visual-audition":
            from .visual_audition import run as visual_audition
            data=visual_audition(args);artifacts={action:args.out/"AUDITION.html","verified-options":args.out/"AUDITION.json","contact-sheet":args.out/"AUDITION.jpg"}
        elif action=="visual-review":
            from .visual_workflow import render_review
            data=render_review(args);artifacts={action:args.out/"REVIEW.html","evidence":args.out/"REVIEW-EVIDENCE.json","comparison":args.out/"COMPARE.jpg"}
        elif action=="visual-preflight":
            from .visual_workflow import preflight
            data=preflight(args);artifacts={action:args.out}
            if not data['evidence_complete']:code=cli.FINDINGS
        elif action=="visual-swatch":
            from .visual_swatch import swatches
            data=swatches(args);artifacts={action:args.out/"bindings.json"}
        elif action=="visual-brush":
            from .visual_book import read
            from .visual_brush import region
            data={"selected":region(read(args.book/"book.json"),args.book,read(args.selection))}
        elif action in ("visual-edit","visual-cost"):
            from .visual_choices import edit
            data=edit(args);artifacts=({action:args.out/"COST.json"} if action=="visual-cost" else {action:args.out/"map.pugc","comparison":args.out/"COMPARE.jpg"})
        elif action=="sector-draft":
            from .sector_draft import run as draft
            data=draft(args);data.update(visual_state="geometric_draft_not_visual_acceptance",next="Open real textured source and native cameras, iterate and use visual-preflight; NAV success does not prove visual quality.");artifacts={action:args.out/"RESULT.json","baseline":args.out/"baseline.pugc","structures":args.out/"structures.pugc","visual-defects":args.out/"visible-defects.json"}
        elif action=="sector-cameras":
            from .sector_camera_route import make
            if args.out.suffix.lower()!=".json" or args.out.exists():raise ValueError("Choose a new .json output; existing files are never replaced.")
            (dest,)=output_paths([args.out],inputs=[args.reference,args.survey])
            spec=make(refscene.read_ref(args.reference),json.loads(args.survey.read_bytes()),args.positions,args.directions,args.seed)
            atomic_write(dest,refscene.encoded(spec));data={"camera_count":len(spec["cameras"]),"region":spec["region"],"seed":args.seed,
                "limits":"Finite source-supported positions, not a visibility or playability certificate. Review omissions and choose independent player views."};artifacts={action:dest}
        elif action=="surface-cover":
            from .sector_rect_cover import layout
            if args.out.suffix.lower()!=".json" or args.out.exists():raise ValueError("Choose a new .json output; existing files are never replaced.")
            (dest,)=output_paths([args.out],inputs=[args.outline]);full=layout(json.loads(args.outline.read_bytes()))
            atomic_write(dest,refscene.encoded(full));data={k:v for k,v in full.items() if k!="panels"};artifacts={action:dest}
        elif action=="sector-context":
            from .sector_context import assemble
            if args.out.suffix.lower()!=".json" or args.out.exists():raise ValueError("Choose a new .json output; existing files are never replaced.")
            (dest,)=output_paths([args.out],inputs=[args.world,args.base,args.sector_recipe,args.meshes])
            full,data=assemble(json.loads(args.world.read_bytes()),json.loads(args.sector_recipe.read_bytes()),args.base,args.meshes)
            atomic_write(dest,refscene.encoded(full));artifacts={action:dest}
        elif action=="sector-review":
            from .sector_gate import run as compare_drafts
            data=compare_drafts(args);artifacts={action:args.out}
            if data["decision"]!="no_material_regression_observed":code=cli.INVALID
        elif action=="sector-audit":
            from .sector_audit import run as audit
            data=audit(args)
            if data.get("passed") is False:code=cli.INVALID
            if args.out:artifacts["report"]=args.out
            if args.sheet:artifacts["sheet"]=args.sheet
        elif action == "image":
            from .refviews import image_guide

            ref = refscene.read_ref(args.reference) if args.reference else None
            data = image_guide(
                args.source,
                kind=args.kind,
                controls=args.tie,
                queries=args.pixel,
                mirror=args.mirror_x,
                ref=ref,
            )
            if args.out:
                if args.out.suffix.lower() != ".json":
                    raise ValueError("Choose a .json path for an image companion.")
                (dest,) = output_paths([args.out], inputs=[args.source, args.reference])
                atomic_write(dest, refscene.encoded(data))
                artifacts = {"image_companion": dest}
        else:
            ref = refscene.read_ref(args.reference)
            if action == "show":
                data = refscene.browse(
                    ref,
                    part=args.part,
                    region=args.region,
                    offset=args.offset,
                    limit=args.limit,
                )
            elif action == "probe":
                data = refscene.probe(ref, args.at, args.axis)
            elif action == "section":
                from .refsection import section

                data = section(
                    ref,
                    axis=args.axis,
                    at_cm=args.at_cm,
                    part_id=args.part,
                    simplify_cm=args.simplify_cm,
                )
                if (
                    not 0 <= args.offset
                    or not 1 <= args.limit <= 100
                    or not 2 <= args.max_points <= 1024
                ):
                    raise ValueError("offset >=0; limit 1–100; max-points 2–1024")
                if args.out:
                    if args.out.suffix.lower() != ".json":
                        raise ValueError("Use a .json contour path.")
                    (dest,) = output_paths((args.out,), inputs=(args.reference,))
                    atomic_write(dest, refscene.encoded(data))
                    artifacts = {"contours": dest}
                rows = data["contours"]
                idx = args.offset + args.limit
                data = {
                    **data,
                    "total_contours": len(rows),
                    "next_offset": idx if idx < len(rows) else None,
                    "contours": [
                        {
                            **row,
                            "point_count": len(row["points_cm"]),
                            "points_truncated": len(row["points_cm"]) > args.max_points,
                            "points_cm": row["points_cm"][: args.max_points],
                        }
                        for row in rows[args.offset : idx]
                    ],
                }
            elif action == "site":
                from .refsite import site

                data = site(
                    ref,
                    args.floor_cm,
                    base_level=args.base_level,
                    step_cm=args.step_cm,
                    parts=args.part,
                )
            elif action == "witness":
                from .refwitness import check, load_spec

                data = check(ref, args.pugc, args.meshes, load_spec(args.checks))
                if not data["passed"]:
                    code = cli.INVALID
            elif action == "fit":
                from .reffit import suggest

                data = suggest(
                    ref,
                    args.part,
                    args.meshes,
                    query=args.query,
                    object_ids=args.ids,
                    limit=args.limit,
                )
            else:
                from .refviews import sheets

                if args.out and args.out.suffix.lower() != ".png":
                    raise ValueError("Use a .png path for the diagnostic sheet.")
                comp = action == "compare"
                protected = [args.reference] + (
                    [args.pugc, Path(str(args.pugc) + ".json"), args.meshes]
                    if comp
                    else []
                )
                data = sheets(
                    ref,
                    map_path=args.pugc if comp else None,
                    meshes=args.meshes if comp else None,
                    assembly=args.assembly if comp else None,
                    size=args.size,
                    out=args.out,
                    tolerance=args.tolerance_cm if comp else 35,
                    min_iou=args.min_iou if comp else None,
                    min_close=args.min_close if comp else None,
                    inputs=protected,
                )
                if args.out:
                    artifacts = {"sheet": args.out}
                if data["passed"] is False:
                    code = cli.INVALID
        diagnostics = (
            []
            if not code
            else [
                cli.diagnostic(
                    "visual_evidence_incomplete" if action=="visual-preflight" else "reference_gate_failed",
                    "Visual evidence is incomplete; do not promote the draft." if action=="visual-preflight" else "One or more declared geometric gates failed.",
                    "Open the preflight report, render and compare the missing views/alternatives/revisions." if action=="visual-preflight" else "Inspect the overlay and fix specific misses before publishing.",
                )
            ]
        )
        result = cli.response(
            data, artifacts=artifacts, diagnostics=diagnostics, exit_code=code
        )
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, code="reference_invalid")
    except ModuleNotFoundError as exc:
        result = cli.from_error(
            cli.CliError(
                cli.RESOURCE,
                "reference_dependencies_missing",
                str(exc),
                "Install pubg-ugc-toolkit[sector] for sector planning, or [geometry] for reference measurements.",
            )
        )
    if args.json:
        return result
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return result["exit_code"]


def agent_data(data):
    if "total_matching" in data:

        def part(p):
            return {
                "id": p["id"],
                "name": p["name"],
                "material": p["material"],
                "center_cm": p["obb"]["center_cm"],
                "size_cm": p["obb"]["size_cm"],
                "yaw_deg": p["obb"]["yaw_deg"],
                **({"appearance": p["appearance"]} if p.get("appearance") else {}),
            }

        return {**data, "parts": [part(p) for p in data["parts"]]}
    if "witnesses" in data:
        bad = [x for x in data["witnesses"] if x["status"] != "pass"]
        return {
            **{k: v for k, v in data.items() if k != "witnesses"},
            "first_failures": bad[:12],
            "more_failures": max(0, len(bad) - 12),
        }
    if "candidates" in data:
        rows = []
        for c in data["candidates"]:
            fit = c["fit"]
            rows.append(
                {
                    k: c[k]
                    for k in (
                        "objectId",
                        "name",
                        "weight",
                        "confidence",
                        "recommendation",
                        "compose_add",
                    )
                }
                | {
                    k: fit.get(k)
                    for k in (
                        "mean_projection_iou",
                        "worst_projection_iou",
                        "projected_gap_block_risk",
                    )
                }
                | {
                    "material_hints": c["materials"].get("matched_hints", []),
                    "notes": c.get("notes", []),
                }
            )
        return {
            **{k: v for k, v in data.items() if k != "candidates"},
            "candidates": rows,
        }
    return data
