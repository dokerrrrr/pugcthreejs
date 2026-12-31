"""Compile only the author's visual decisions to stock objects; render that saved pair in registered views."""
from hashlib import sha256
from pathlib import Path
import math, re
import numpy as np
from PIL import Image,ImageDraw
from .visual_book import read,save,fresh,capture
from .visual_author import select
from .visual_fitting import geometry,native_operation,finite

# No source-derived layout mode: the only constructive primitive is one named
# native prop at one author-specified point. A list is a batch, not a selector.
SCHEMA = "pugc.manual-reference-choices/1"
REVISION = "pugc.manual-reference-revision/1"
KEYS = {"key", "mode", "stock", "id", "view", "at", "position_game_cm", "orientation",
        "anchor", "rotate_deg", "native_front", "normal_game", "size_cm", "shift_game_cm", "expose_cm",
        "anchor_only", "protect_walk", "reason", "photo", "analogue_reason"}

def validate(b, base, row):
    if not isinstance(row,dict) or set(row)-KEYS:
        raise ValueError("Expected one explicit placement or omission. No brushes, feature lists, fitted surfaces, repeats or automatic stock selection.")
    q=dict(row)
    if q.get("mode") not in ("place","omit"):
        raise ValueError("Manual reference authoring supports only explicit mode: place or omit, never a fitted source feature.")
    if not isinstance(q.get("key"),str) or not re.fullmatch(r"[\w:-]{1,90}",q["key"]):
        raise ValueError("Give every author decision a distinct stable key.")
    if q["mode"]=="omit":
        if set(q)-{"mode","key","reason"}:raise ValueError("Omission needs only the chosen decision key and optional reason.")
        return q
    if type(q.get("stock")) is not int or not 1<=q["stock"]<10**7:
        raise ValueError("Choose one native stock objectId.")
    at="at" in q; world="position_game_cm" in q
    if at==world:raise ValueError("Choose exactly one explicit game point or one visible source pixel, not a feature or box alone.")
    if at and "view" not in q:raise ValueError("A pixel placement requires its explicit original view number.")
    view=q.get("view",1)
    if type(view) is not int or not 1<=view<=len(b["source_views"]):raise ValueError("Invalid source view number.")
    if at:
        resolved=select(b,base,view,q["at"])
        if resolved is None or ("id" in q and resolved!=q["id"]):raise ValueError("The chosen original pixel is not on that visible feature.")
        q["id"]=resolved
    elif world:
        finite(q["position_game_cm"],(3,),"explicit game XYZ")
    if "id" in q and (not isinstance(q["id"],str) or q["id"] not in b["original_features"]):
        raise ValueError("Unknown source feature.")
    if "photo" in q and (type(q["photo"]) is not int or not 1<=q["photo"]<=len(b["original_photos"])):
        raise ValueError("Unknown original photograph.")
    orient=q.get("orientation","upright")
    if orient not in ("upright","parallel"):raise ValueError("Choose upright native axes or parallel to the selected face.")
    if "expose_cm" in q:
        from .ugc_validation import finite as finite_number
        if orient != "parallel" or q.get("anchor", "front") != "front":
            raise ValueError("expose_cm requires parallel orientation and the front anchor.")
        if not finite_number(q["expose_cm"]) or q["expose_cm"] < 0:
            raise ValueError("expose_cm must be finite and nonnegative.")
    if orient=="parallel":
        if q.get("native_front") not in ("+x","-x","+y","-y","+z","-z") or "size_cm" not in q:
            raise ValueError("For parallel placement choose the signed native_front, width, height, and depth. There is no automatic face.")
        if world and "normal_game" not in q:raise ValueError("A world-space parallel face needs its author-specified normal_game.")
    elif "native_front" in q or "normal_game" in q:raise ValueError("Native front and face normal are for parallel placement only.")
    if at and "normal_game" in q:raise ValueError("A clicked face already provides its measured normal.")
    return q

def decisions(doc,b,book):
    if (not isinstance(doc,dict) or set(doc)!={"schema","geometry_sha256","choices"}
            or doc["schema"]!=SCHEMA or doc["geometry_sha256"]!=b["geometry_sha256"]
            or not isinstance(doc["choices"],list) or len(doc["choices"])>3000):
        raise ValueError("Expected an explicit manual-reference choices document for this geometry. A source book, report, legacy fit or compose recipe is not a placement decision.")
    result=[validate(b,book,r) for r in doc["choices"]]
    if len({q["key"] for q in result})!=len(result):raise ValueError("Decision keys within one batch must be unique.")
    return result

def compose(b,book,choices,mesh,stock,paths,*,cost=False):
    from .refscene import read_ref
    from .mesh_library import MeshLibrary
    from .visual_identity import stock_type,identity_evidence
    from .visual_place import placement
    # Python callers pass the same validated primitives as CLI. Never trust a
    # previous revision, audition document, or an allegedly normalized row.
    chosen=decisions({"schema":SCHEMA,"geometry_sha256":b["geometry_sha256"],"choices":choices},b,book)
    count=sum(q["mode"]=="place" for q in chosen)
    if not cost and count>b["local_budget"]:raise ValueError("Explicit choices exceed the declared native-object budget.")
    ops=[];log=[];native={};parts=None
    with MeshLibrary(mesh) as lib:
        for q in chosen:
            key=q["key"]
            if q["mode"]=="omit":
                log.append({"key":key,"status":"author_omission","reason":q.get("reason")})
                continue
            oid=q["stock"];item=stock.get(str(oid),{})
            if item.get("type")!="Prop":raise ValueError("Chosen catalogue ID is not a native prop.")
            defs=[b["original_features"][q["id"]]] if "id" in q else []
            types={d["original_visual_type"] for d in defs if d.get("original_visual_type")}
            tp=stock_type(item.get("name"));proof=identity_evidence(types,tp,q)
            tri=None
            if "at" in q:
                if parts is None:
                    ref=read_ref(book/"local-only/source.ref.json.gz")
                    if ref["geometry_sha256"]!=b["geometry_sha256"] or ref["source"]["sha256"]!=b["source"]["sha256"]:
                        raise ValueError("Source measurements do not match the visual book.")
                    parts={x["id"]:x for x in ref["parts"]}
                tri=geometry(parts,defs)
            ((center,R,size,stock_id),),measured=placement(q,tri,b["source_views"][q.get("view",1)-1],b["size"],lib.geometry(oid))
            label=sha256(key.encode()).hexdigest()[:14]
            op,fit=native_operation(lib,stock_id,center,R,size,q,"manual-"+label,label,q.get("orientation")=="parallel")
            if op["id"] in native:raise ValueError("Native decision identity collision; choose a different key.")
            if q.get("protect_walk"):
                from .visual_fitting import avoids_walking_body
                if not paths:raise ValueError("No walking evidence available for the requested clearance check.")
                if not avoids_walking_body(np.array(fit["native_oBB_center_cm"]),R,np.array(fit["visible_basis_extent_cm"]),paths):
                    raise ValueError("Explicit placement intersects measured original standing space.")
                fit["original_nav_standing_overlap"]="none observed"
            ops.append(op);native[op["id"]]=key
            log.append({"key":key,"mode":"place","original_features":[q["id"]] if defs else [],"stock_id":oid,
                        "stock_name":item["name"],"identity_evidence":proof,"reason":q.get("reason"),
                        "native_instances":[op["id"]],"geometry_measurements":measured,"native_fits":[fit]})
    return ops,log,native

def comparison(dest,book,b,views):
    cols=2;w,h=245,153;n=len(views);sheet=Image.new('RGB',(2*w*cols,(h+35)*math.ceil(n/cols)+63),(27,32,37));draw=ImageDraw.Draw(sheet)
    draw.text((8,5),'Paired actual source render | saved native PUGC. Same registered camera, lens and viewport.',fill='white')
    draw.text((8,27),'Source may use documented material proxies. Additional authentic source photos in original book. No client test.',fill=(200,207,210))
    for i,q in enumerate(views):
        s=b['source_views'][i]
        if s['camera_sha256']!=q['camera_sha256']:raise ValueError('Native camera did not match original.')
        x=i%cols*w*2;y=i//cols*(h+35)+60
        for k,p in enumerate((book/'images'/s['file'],dest/'views'/q['file'])):
            with Image.open(p) as im:sheet.paste(im.convert('RGB').resize((w,h),Image.Resampling.LANCZOS),(x+k*w,y))
        for k,label in enumerate(('SOURCE '+str(i+1),'NATIVE '+str(i+1))):draw.text((x+k*w+5,y+h+3),label,fill='white')
    sheet.save(dest/'COMPARE.jpg',quality=90)
    # Higher-detail per-camera comparison and readily available separate photo panel.
    import html,os
    pages=[]
    for i,q in enumerate(views):
        s=b['source_views'][i];src=os.path.relpath(book/'images'/s['file'],dest)
        pages.append('<section><h3>'+html.escape(q['title'])+'</h3><div class="pair"><img src="'+html.escape(src,quote=True)+'"><img src="views/'+q['file']+'"></div></section>')
    photos=''.join('<figure><img src="'+html.escape(os.path.relpath(book/'images'/p['file'],dest),quote=True)+'"><figcaption>'+html.escape(p['credit']+' | '+p['title'])+'</figcaption></figure>' for p in b['original_photos'])
    (dest/'REVIEW.html').write_text('<meta charset=utf-8><title>Compare actual native revision</title><style>body{background:#20272c;color:white;font:16px system-ui}.pair,.photos{display:flex;flex-wrap:wrap}.pair img{width:50%}figure{width:31%;margin:1%}figure img{width:100%}</style><h1>Ревизия · слева исходный рендер, справа сохранённая нативная карта</h1><h2>Настоящие исходные скриншоты (отдельные камеры)</h2><div class=photos>'+photos+'</div>'+''.join(pages),encoding='utf8')

def edit(a):
    from .visual_native import _cli,_pin
    from .resources import PROFILE,CATALOG
    from .scene import map_scene,texture_scene
    from .materials import read_bindings
    from .rendering import check_chromium
    book=a.book.resolve();b=read(book/'book.json');doc=read(a.choices)
    if a.out.resolve().is_relative_to(book) or (a.previous and a.out.resolve().is_relative_to(a.previous.resolve())):
        raise ValueError('Keep native work outside the original book and earlier revision.')
    incoming=decisions(doc,b,book);pool={};previous=None
    if a.previous:
        prev=read(a.previous/'REVISION.json');previous=_pin(a.previous/'map.pugc')
        if prev.get('schema')!=REVISION or prev.get('native_pair_sha256')!=previous or prev.get('geometry_sha256')!=b['geometry_sha256']:
            raise ValueError('Expected a matching saved manual revision. Legacy maps remain viewable but are not manual decision histories.')
        old=decisions({'schema':SCHEMA,'geometry_sha256':b['geometry_sha256'],'choices':prev['choices']},b,book)
        pool={r['key']:r for r in old}
    pool.update((q['key'],q) for q in incoming)
    stock=read(PROFILE);walking=book/'local-only/walk-polygons.json';wp=read(walking) if walking.is_file() else {'polygons':[]}
    dry=getattr(a,'ref_action','visual-edit')=='visual-cost'
    ops,logs,mapping=compose(b,book,list(pool.values()),a.meshes,stock['objects'],wp['polygons'],cost=dry)
    if dry:
        dest=fresh(a.out);stats={'native_cost':len(ops),'local_limit':b['local_budget'],'over_budget':max(0,len(ops)-b['local_budget']),'unbuilt':sum(1 for x in logs if x.get('status')=='unbuilt_not_silently_fitted'),'elections':len(pool),'native_created':0}
        save(dest/'COST.json',{'geometry_sha256':b['geometry_sha256'],**stats,'choices':list(pool.values()),'native_by_decision':logs});return stats
    check_chromium(a.chromium);dest=fresh(a.out);base=dest/'base.json';_cli('init',base,'--name',a.name or 'Visual reconstruction')
    from .manual_reference import stamp_project
    stamp_project(base)
    rp=dest/'map.recipe.json';p=dest/'map.pugc';rec={'schema':1,'base_sha256':sha256(base.read_bytes()).hexdigest(),'operations':ops,'checks':[{'id':'first-visible-decision','type':'position','instance':ops[0]['id'],'expected_cm':ops[0]['fields']['at_cm'],'tolerance_cm':.05}] if ops else []}
    save(rp,rec);_cli('compose',base,rp,'--meshes',a.meshes,'--out',p);pin=_pin(p);scene=map_scene(p,a.meshes,receipt_path=Path(str(p)+'.json'))
    texture_scene(scene,a.textures,read(CATALOG/'texture_material_candidates.json'),read_bindings(None),meshes=a.meshes,policy='strict')
    (dest/'views').mkdir();cams=b['source_views']
    if a.views is not None:
        if not 1<=a.views<=len(cams):raise ValueError('Invalid number of source cameras to replay.')
        cams=cams[:a.views]
    results,version=capture(scene,dest/'views',cams,b['size'],a.chromium,False);comparison(dest,book,b,results)
    if _pin(p)!=pin:raise ValueError('Saved native pair changed during review.')
    report={'schema':REVISION,'geometry_sha256':b['geometry_sha256'],'native_pair_sha256':pin,'binary_sha256':sha256(p.read_bytes()).hexdigest(),'companion_sha256':sha256(Path(str(p)+'.json').read_bytes()).hexdigest(),'previous_pair_sha256':previous,'choices':list(pool.values()),'native_by_decision':logs,'native_count':len(ops),'local_limit':b['local_budget'],'global_outside_allocation':b['outside_budget'],'global_reserve':b['reserve'],'source_views_replayed':results,'native_texture_report':scene.material_report,'chromium':version,'can_overlap_and_bury':True,'client_tested':False,'limits':'Review visual differences at all original cameras and against authentic photos. Available render meshes are not game collision. No visual acceptance inferred from number of objects or camera registration.'}
    from .visual_workflow import write_review,ADVICE
    write_review(dest,book,b,p,cams,results,dest/'views',expected_pair=pin)
    report['visual_state']='draft_comparison_ready';report['next']=ADVICE
    save(dest/'REVISION.json',report);return {k:report[k] for k in ('native_pair_sha256','previous_pair_sha256','native_count','local_limit','client_tested')}|{'registered_native_views':len(results),'review':str(dest/'REVIEW.html'),'state':'draft_comparison_ready','next':ADVICE}
