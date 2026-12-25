"""Relative authoring gate for saved geometry as seen from source-backed playable surfaces.

Only first-hit rays from inside the declared playable area count. A wall behind
the first hit cannot improve or degrade the result. This is a reading aid and
reject-only safety net, not certification of the source or the PUBG game.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from . import refscene
from .sector_audit import _source, _native, _unknown
from .sector_audit_geometry import Surfaces, make_frame, clip_rays, packet_hits
from .sector_refine_witness import _known_floors, _spread
from .ugc_project import read_saved_pair
from .ugc_storage import atomic_write, output_paths

def _contract(plan, survey, ref):
    if plan.get("schema")!="pugc.sector-plan/1" or plan.get("roi_cm")!=survey.get("roi_cm"):
        raise ValueError("Use the same full-map sector plan, source and survey.")
    geom=ref.get("geometry_sha256")
    if not geom or (plan.get("geometry_sha256")!=geom and (plan.get("source_sha256")!=ref.get("source",{}).get("sha256") or plan.get("reference_alignment")!=ref.get("alignment"))):
        raise ValueError("Reference geometry must match the plan or be a detailed reimport of the same source and alignment.")
    roi=np.asarray(plan["roi_cm"],float).reshape(2,3); a=plan["map_allocation"]; cap=plan["sector_cap"]
    if not np.isfinite(roi).all() or np.any(roi[1]<=roi[0]) or not 1<=cap<=3000 or a["target"]+a["shared"]!=cap or cap+a["rest"]+plan["unspent_reserve"]+plan["unused_unallocated"]!=plan["global_budget"]:
        raise ValueError("Invalid sector bounds or global budget ledger.")
    shared={r["id"] for r in plan["items"] if r["owner"]=="shared"}
    if len(shared)!=a["shared"]:raise ValueError("Non-unique or missing shared placements in the plan.")
    return roi,cap,shared

def _records(pugc,pin):
    if not pin:raise ValueError("Both exact saved pair hashes from release-status are required.")
    raw,side,identity=read_saved_pair(pugc,expected_pair=pin)
    return {m["id"]:r for m,r in zip(side["instances"],raw["objects"],strict=True)},identity

def _families(direction,kind,idx,a,src,eye):
    horizontal=np.linalg.norm(direction[:,:2],axis=1);ch=np.arctan2(direction[:,1],direction[:,0])
    quadrant=np.floor(np.mod(ch+np.pi/4,2*np.pi)/(np.pi/2)).astype(int)
    hit=np.isfinite(a);slope=np.zeros(len(idx))
    if np.any(hit):slope[hit]=abs(src.normals[idx[hit],2])
    return {"floor_support":(kind==1)&hit&((eye[2]-a*abs(direction[:,2]))<=eye[2]-5)&(slope>=.65),
            "open_eye_space":(kind==0)&(horizontal>.85)&(a>130),
            "cover_landmarks":(kind==2)&hit,
            "visible_floor_or_roof":(kind==0)&hit&(slope>=.65),
            "visible_near_walls":(kind==0)&hit&(slope<.65)&(a<=700),
            "visible_far_walls":(kind==0)&hit&(slope<.65)&(a>700),
            **{f"visible_walls_quadrant_{i}":(kind==0)&hit&(slope<.65)&(quadrant==i) for i in range(4)}}

def _rate(aa,bb,tol,empty_only=False):
    if empty_only:return bb>105
    finite=np.isfinite(aa);out=np.zeros(len(bb),bool)
    both=finite&np.isfinite(bb);out[both]=abs(aa[both]-bb[both])<=tol
    return out

def _thresholds(results, independent_unknown):
    """Do not pool a wall loss with a gain on floors. Fractions use a fixed source denominator."""
    fail=[];included=0
    for k,row in results.items():
        n,pre,post=row["cases"],row["baseline_pass"],row["candidate_pass"]
        if n==0:continue
        if k in ("floor_support","open_eye_space") or k.startswith("visible_"):included+=1
        if k.startswith("cover_id:"):
            allowance=0 if pre>=2 and post==0 else max(1,int(.12*n))
        elif k.startswith("view:"):
            if n<18:continue
            allowance=max(3,int(.12*n))
        else:allowance=(0 if k=="cover_landmarks" and n<32 else max(1,int(.025*n)))
        if pre-post>allowance:fail.append({"family":k,"lost_net":pre-post,"permitted_net":allowance,"cases":n,"evidence":independent_unknown})
    return fail,included

def _existing_contract(plan, base, expected_sha, before, after):
    """Only preexisting, identity-pinned, unmodified native rows can draw from the reserve."""
    if (base is None) != (expected_sha is None):
        raise ValueError("Supply original --base and its --expected-base-sha256 together.")
    if base is None:
        return {}, []
    from .ugc_project import game_records
    raw=Path(base).read_bytes()
    if sha256(raw).hexdigest()!=expected_sha:
        raise ValueError("Base digest differs from the original compose recipe.")
    project=json.loads(raw); rows=project.get("instances")
    if not isinstance(rows,list) or len(rows)>plan["unspent_reserve"]:
        raise ValueError("The original base is invalid or exceeds the preallocated reserve.")
    expected={m["id"]:r for m,r in zip(rows,game_records(project)["objects"],strict=True)}
    if len(expected)!=len(rows) or set(expected)&{r["id"] for r in plan["items"]}:
        raise ValueError("Base IDs must be unique and disjoint from proposed sector placements.")
    if any(before.get(k)!=r for k,r in expected.items()):
        raise ValueError("The baseline does not preserve the original base; choose the correct base and saved pair.")
    changed=sorted(k for k,r in expected.items() if after.get(k)!=r)
    return expected, changed


def review(plan,survey,ref,baseline,candidate,meshes,basepin,candpin,*,base=None,expected_base_sha256=None):
    roi,cap,shared=_contract(plan,survey,ref);frame=make_frame(ref,roi,"game")
    br,bi=_records(baseline,basepin);cr,ci=_records(candidate,candpin)
    existing,changed_base=_existing_contract(plan,base,expected_base_sha256,br,cr)
    unchanged_base_count=len(existing)-len(changed_base)
    charged_records=len(cr)-unchanged_base_count
    missing=sorted(k for k in shared if k not in br or not (k in cr and cr[k]==br[k]))
    rb=Surfaces.build(_source(ref,frame,set(),set()));surf=[];ident=[]
    for p,pin in ((baseline,basepin),(candidate,candpin)):
        ss,ii=_native(p,meshes,frame,pin);surf.append(ss);ident.append(ii)
    if ident[0]['meshes_sha256']!=ident[1]['meshes_sha256']:raise ValueError("Stock mesh pack changed during comparison.")
    ix=[s.index() for s in (rb,*surf)]
    unknown,info=_unknown(ref,frame,[])
    feet,_=_known_floors(survey["walkable"],rb.triangles,rb.normals,roi)
    if len(feet)<4:raise ValueError("Insufficient known source floor under declared navigation; cannot rank two releases.")
    feet=feet[np.sort(np.unique(np.floor(feet/[115,115,45]).astype(int),axis=0,return_index=True)[1])]
    anchors=_spread(feet,24)
    theta=(np.arange(56)+.37)*(2*np.pi/56);pitch=np.array([-.60,-.24,-.05,.12,.34,.66])
    tt,pp=np.meshgrid(theta,pitch);radial=np.stack([np.cos(tt)*np.cos(pp),np.sin(tt)*np.cos(pp),np.sin(pp)],axis=-1).reshape(-1,3)
    probes=np.array([[0,0,-1],*[np.array([.43*np.cos(t),.43*np.sin(t),-1])/np.sqrt(1+.43**2) for t in theta[::7]]])
    marks=[]
    for row in survey.get("landmarks",[]):
        if row.get("role")!="cover":continue
        o=np.asarray(row["center_cm"],float);size=np.asarray(row["size_cm"],float);axes=np.asarray(row.get("axes",np.eye(3)),float)
        if o.shape!=(3,) or size.shape!=(3,) or axes.shape!=(3,3) or np.any(size<=0) or not np.isfinite(o).all():continue
        if np.any(o<roi[0]) or np.any(o>roi[1]):continue
        marks.append((str(row["id"]),o,axes,size/2))
    if len(marks)>600:raise ValueError("More than 600 cover witnesses in this sector; split the test.")
    sets=[{},{}];examples=[];views=[];positive=Counter();paired_coverage=[0,0];eye_source_near=0
    def tally(d,key,mask,old,new):
        x=d.setdefault(key,{'cases':0,'baseline_pass':0,'candidate_pass':0,'improved':0,'regressed':0})
        for k,m in (('cases',mask),('baseline_pass',mask&old),('candidate_pass',mask&new),('improved',mask&~old&new),('regressed',mask&old&~new)):x[k]+=int(np.count_nonzero(m))
    for ai,f in enumerate(anchors):
      for height in (75.,158.):
        eye=f+[0,0,height]
        if np.any(eye>roi[1]) or np.any(eye<roi[0]):continue
        md=[];mh=[]
        for key,o,axes,h in marks:
            v=o-eye;mag=np.linalg.norm(v)
            if 35<mag<=4500:md.append(v/mag);mh.append((key,o,axes,h))
        dirs=np.vstack((radial,probes,*([np.array(md)] if md else [])))
        kind=np.r_[np.zeros(len(radial),int),np.ones(len(probes),int),np.full(len(md),2,int)]
        enter,leave,allowed=clip_rays(eye,dirs,roi[0],roi[1],.4,6000)
        # A ray that exits the sector before even a body can fit is not evidence of an open passage.
        aa,idx=packet_hits(ix[0],eye,dirs,enter,leave,allowed)
        distances=[packet_hits(x,eye,dirs,enter,leave,allowed)[0] for x in ix[1:]]
        masked=np.zeros(len(dirs),bool)
        for _,lo,hi in unknown:
            first,_,crosses=clip_rays(eye,dirs,lo,hi,enter,leave)
            masked|=allowed&crosses&(first<=aa)
        ga=_families(dirs,kind,idx,aa,rb,eye)
        # Floor witnesses must sample the support beneath this NAV tier, not an arbitrary lower floor.
        z=np.full(len(aa),-1e30);valid=np.isfinite(aa);z[valid]=eye[2]+aa[valid]*dirs[valid,2]
        ga['floor_support'] &= abs(z-f[2])<=35
        ga['open_eye_space'] &= leave>=130
        for j,(key,o,axes,h) in enumerate(mh,len(radial)+len(probes)):
            ga['cover_landmarks'][j]=np.isfinite(aa[j]) and np.all(abs((eye+aa[j]*dirs[j]-o)@axes.T)<=h+12.)
            if ga['cover_landmarks'][j]:positive[key]+=1
        # No cross-credit among essential cover items or between opposite views of the same route.
        first_cover=len(radial)+len(probes)
        for j,(key,*_) in enumerate(mh,first_cover):
            if ga['cover_landmarks'][j]:
                single=np.zeros(len(dirs),bool);single[j]=True;ga['cover_id:'+key]=single
        quad=np.floor(np.mod(np.arctan2(dirs[:,1],dirs[:,0])+np.pi/4,2*np.pi)/(np.pi/2)).astype(int)
        for qi in range(4):
            ga[f'view:{ai}:{int(height)}:{qi}']=(quad==qi)&(kind==0)&np.isfinite(aa)
        for k,mask in ga.items():
            pre,post=[_rate(aa,v,18. if k=='floor_support' else 32.,k=='open_eye_space') for v in distances]
            for d,scope in zip(sets,(allowed&~masked,allowed)):
                tally(d,k,mask&scope,pre,post)
            dropped=np.flatnonzero(mask&allowed&~masked&pre&~post)
            if len(dropped) and len(examples)<36:
                j=int(dropped[0]);examples.append({'family':k,'player_cm':eye.round(1).tolist(),'direction':dirs[j].round(3).tolist(),'known_reference_distance_cm':round(float(aa[j]),1) if np.isfinite(aa[j]) else None,'candidate_distance_cm':round(float(distances[1][j]),1) if np.isfinite(distances[1][j]) else None})
        close=allowed&(kind==0)&(leave>130)&(aa>130);eye_source_near+=int(np.count_nonzero(close))
        intr=[int(np.count_nonzero(close&(v<=35.))) for v in distances]
        for i in (0,1):paired_coverage[i]+=intr[i]
        if any(intr):views.append({'player_cm':eye.round(1).tolist(),'near_body_intrusions_rays_base_and_candidate':intr,'known_mesh_only':True})
    failures,n=_thresholds(sets[0],"source_rays_not_crossing_declared_unknown_bounds")
    diagnostic,_=_thresholds(sets[1],"known_surfaces_only_including_uncertain_rays")
    insufficient=(n<3 or not any(o['cases']>=8 for k,o in sets[0].items() if k.startswith('visible_')) or any(ii['unknown_native_mesh_count_unlocalized'] for ii in ident))
    if changed_base:failures.append({'family':'inherited_base_records','changed_or_missing_ids':changed_base})
    if charged_records>cap:failures.append({'family':'sector_budget','candidate_records':len(cr),'charged_sector_records':charged_records,'cap':cap})
    if missing:failures.append({'family':'common_seams','different_from_baseline':missing})
    if paired_coverage[1]-paired_coverage[0]>max(2,int(.01*eye_source_near)):diagnostic.append({'family':'new_known_mesh_inside_playable_eye_space','source_rays':eye_source_near,'baseline':paired_coverage[0],'candidate':paired_coverage[1]})
    result='keep_baseline' if failures else 'manual_review_do_not_promote' if insufficient or diagnostic else 'no_material_regression_observed'
    return {'schema':'pugc.sector-regression-gate/1','decision':result,'baseline':bi,'candidate':ci,'materials_or_client_physics_verified':False,'sector_cap':cap,'candidate_records':len(cr),'charged_sector_records':charged_records,'unchanged_base_records':unchanged_base_count,'base_sha256':expected_base_sha256,'seams_compared':len(shared),'survey_anchors':len(anchors),'player_anchors_sha256':sha256(np.round(anchors,3).astype('<f8').tobytes()).hexdigest(),'covered_landmark_ids_known_mesh_only':len(positive),'failures':failures,'uncertain_or_diagnostic_regressions':diagnostic,'insufficient_unmasked_evidence':bool(insufficient),'known_unmasked':sets[0],'known_mesh_only_including_masked':sets[1],'near_body_examples':views[:12],'examples_of_new_losses':examples,'source_geometry_sha256':ref['geometry_sha256'],'known_mesh_pack_sha256':ident[0]['meshes_sha256'],'unknown_source_instances_in_sector':info['unresolved_pose_origins_inside_sector'],'limits':'Relative, finite geometric observations (cm), not an absolute quality score, in-game collision, materials, or a claim about areas behind the first visible surface. Unknown/occluded source shapes are not certified. Even a non-regression still needs independent viewing and authorized client checks.'}

def run(args):
    if args.out.suffix!='.json' or args.out.exists():raise ValueError("Choose a new .json report path.")
    base=getattr(args,'base',None)
    (dest,)=output_paths([args.out],inputs=[args.plan,args.reference,args.survey,args.baseline,args.candidate,Path(str(args.baseline)+'.json'),Path(str(args.candidate)+'.json'),args.meshes,*([base] if base is not None else [])])
    result=review(json.loads(args.plan.read_text()),json.loads(args.survey.read_text()),refscene.read_ref(args.reference),args.baseline,args.candidate,args.meshes,args.baseline_pair,args.candidate_pair,base=base,expected_base_sha256=getattr(args,'expected_base_sha256',None))
    atomic_write(dest,refscene.encoded(result));return {k:(result[k][:8] if k in ('failures','uncertain_or_diagnostic_regressions') else result[k]) for k in ('decision','baseline','candidate','sector_cap','candidate_records','charged_sector_records','unchanged_base_records','base_sha256','seams_compared','survey_anchors','failures','uncertain_or_diagnostic_regressions','insufficient_unmasked_evidence','limits')}
