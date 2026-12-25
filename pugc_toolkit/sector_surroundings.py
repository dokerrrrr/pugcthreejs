"""Spend *real, already allocated* sector slots on original facades visible
outside the playable crop. Slots are released only by near-total, same-grade
coverage from surviving native panel proposals. A strict local draft is kept.
Only the source geometry/ground is sampled; no evaluation camera is accepted.
"""
from collections import Counter,defaultdict
from hashlib import sha256
import math
import numpy as np
from shapely import Polygon,box,union_all,polygons as trpolys
from .sector_surface import polygons,unit
from .sector_continuity import appearance_only,_roi_polygon,_aligned
from .sector_floor_finish import canon
def rect(r):
    c=np.asarray(r['c']);u,v=np.asarray(r['u'])*r['size'][0]*.5,np.asarray(r['v'])*r['size'][1]*.5
    return np.array([c-u-v,c+u-v,c+u+v,c-u+v])
def duplicate_slots(rows,limit):
    cand=[i for i,r in enumerate(rows) if r['kind']=='panel'];kept=set(cand);removed=[]
    if not cand or limit<1:return removed
    frame={i:np.array([rows[i][k] for k in ('u','v','n')]) for i in cand};corn={i:rect(rows[i]) for i in cand};area={i:np.prod(rows[i]['size'][:2]) for i in cand}
    for i in sorted(cand,key=lambda k:(area[k],rows[k]['id'])):
        r=rows[i]
        if r.get('owner')=='shared' or r.get('force') or r['role']=='cover' or r.get('asset'):continue
        b=frame[i];c=r['c'];w,h=r['size'][:2];region=box(-w/2,-h/2,w/2,h/2);pieces=[]
        for j in sorted(kept-{i}):
            s=rows[j]
            if abs(b[2]@frame[j][2])<.986 or max(area[j],300.)<.12*area[i] or canon(r['material'])!=canon(s['material']):continue
            uv=(corn[j]-c)@b.T
            if max(abs(uv[:,2]))>8.:continue
            a=Polygon(uv[:,:2])
            if a.is_valid and a.intersects(region):pieces.append(a)
        if not pieces:continue
        cover=union_all(pieces,grid_size=.035);gap=region.difference(cover);fraction=gap.area/region.area
        # Do not exchange narrow openings or an unsupported foot-sized corner.
        if fraction<.007 and gap.area<max(40.,min(680.,.002*region.area)):
            kept.remove(i);removed.append(i)
            if len(removed)>=limit:break
    return removed
def _eyes(survey,tri,n,roi,k):
    from .sector_refine_witness import _known_floors,_spread
    g,_=_known_floors(survey['walkable'],tri,n,roi)
    if not len(g):return np.empty((0,3))
    return _spread(g,min(k,len(g)))+[0.,0.,survey.get('eye_height_cm',150.)]

def offers(detail,survey,roi,slots,existing,paid_pair=None,meshes=None,paid_pin=None,consider_local_occlusion=False):
    from .sector_refine_sheets import collect
    from .sector_audit_geometry import packet_hits
    from .triangle_index import TriangleIndex
    pad=min(4400.,max(1400.,float(np.max(roi[1,:2]-roi[0,:2]))));bounds=np.array([roi[0]-[pad,pad,1500],roi[1]+[pad,pad,2200.]])
    # Distinguish a boundary wall required by the playable space from a distant
    # skyline belonging to another sector. Do not spend any local slot outside it.
    distance=min(650.,max(320.,.15*float(min(roi[1,:2]-roi[0,:2]))));vertical=min(670.,max(300.,.31*float(roi[1,2]-roi[0,2])));band=np.array([roi[0]-[distance,distance,vertical],roi[1]+[distance,distance,vertical]])
    # Segment from an original player eye to a near boundary is contained in
    # their convex enclosing band. Do not load distant skyline never chargeable here.
    bounds=np.array([band[0]-[90.,90.,90.],band[1]+[90.,90.,90.]])
    paid=None;paid_blocked=0;distant=0
    if paid_pair is not None:
        from .sector_audit import _native
        from .sector_audit_geometry import make_frame
        if not paid_pin or meshes is None:raise ValueError("Funded exterior needs the exact saved context identity and same native meshes.")
        fr=make_frame(detail,bounds,'game');subset={r['id'] for r in existing}
        paid_geometry,identity=_native(paid_pair,meshes,fr,paid_pin,include_only=None if consider_local_occlusion else subset)
        if identity['unknown_native_mesh_count_unlocalized']:raise ValueError("Cannot debit an unverified outside programme with missing native meshes.")
        paid=paid_geometry.index()
    t,n,a,o,names,mats=collect(detail,bounds,maximum_triangles=480000);valid=np.array([not appearance_only(m) and not any(f in m.casefold() for f in ('glass','grate','fence','rail','branch','leaf','water','chainlink','decal','banner','netting')) for m in mats])[o]
    t,n,a,o=t[valid],n[valid],a[valid],o[valid];eye=_eyes(survey,t,n,roi,24)
    if len(eye)==0:return [],{'known_play_eyes':0}
    tree=TriangleIndex(t.reshape(-1,3),np.arange(3*len(t)).reshape((-1,3)));pts=[];inds=[]
    base=np.arange(80)*2*np.pi/80.;tilts=np.deg2rad([-29,-16,-7,2,10,19,30,43]);yy,pp=np.meshgrid(base,tilts);yy,pp=yy.ravel(),pp.ravel();far=max(5200.,pad*1.85)
    for i,e in enumerate(eye):
        ang=yy+(i*.38196601125%1)*2*np.pi/80.;ray=np.c_[np.cos(pp)*np.cos(ang),np.cos(pp)*np.sin(ang),np.sin(pp)]
        d,h=packet_hits(tree,e,ray,np.ones(len(ray)),np.full(len(ray),far),np.ones(len(ray),bool));valid=h>=0
        if not valid.any():continue
        q=e+ray[valid]*d[valid,None];h=h[valid];outside=(np.any(q<roi[0]-np.array([25.,25.,35.]),1)|np.any(q>roi[1]+[25.,25.,35.],1))&(abs(n[h,2])<.45)
        near=np.all(q>=band[0],1)&np.all(q<=band[1],1);distant+=int(np.count_nonzero(outside&~near));outside&=near
        if paid is not None and outside.any():
            ii=np.flatnonzero(valid)[outside];dd=d[ii];pd,pi=packet_hits(paid,e,ray[ii],np.ones(len(ii)),dd+28.,np.ones(len(ii),bool))
            old=(pi>=0)&(pd<=dd+28.);paid_blocked+=int(old.sum());outside[np.flatnonzero(outside)[old]]=False
        pts.extend(q[outside]);inds.extend(h[outside])
    if not len(inds):return [],{'known_play_eyes':len(eye),'outside_facade_hits':0,'distant_scenery_not_debited_to_sector':distant,'excluded_unchargeable_distant_world':True,'already_paid_local_occlusion_examined':bool(consider_local_occlusion),'observations_already_satisfied_or_occluded_by_paid_native_exterior':paid_blocked}
    pts=np.asarray(pts);inds=np.asarray(inds);cen=roi.mean(0);nt=n.copy();maj=np.argmax(abs(nt),axis=1);nt*=np.where(nt[np.arange(len(n)),maj]<0,-1,1)[:,None]
    ya=np.arctan2(nt[:,1],nt[:,0]);yb=np.rint(ya/np.deg2rad(2)).astype(int);vb=np.rint(nt[:,2]/.04).astype(int)
    zz=np.clip(vb*.04,-1.,1.);ang=yb*np.deg2rad(2);nn=np.c_[np.sqrt(1-zz**2)*np.cos(ang),np.sqrt(1-zz**2)*np.sin(ang),zz]
    depth=np.einsum('ij,ij->i',t.mean(1)-cen,nn);db=np.rint(depth/7.).astype(int);materials=[canon(x) for x in mats];gg={}
    eligible=np.flatnonzero(abs(n[:,2])<.48);groups=defaultdict(list);key_by_index={}
    for k in eligible:
        key=(int(yb[k]),int(vb[k]),int(db[k]),materials[o[k]]);groups[key].append(k);key_by_index[k]=key
    byhit=defaultdict(list)
    for j,k in enumerate(inds):
        key=key_by_index.get(k)
        if key is not None:byhit[key].append(j)
    res=[];gcount=0
    # Exclude surfaces already represented by a measured exterior placement.
    # If no exterior is in this source programme, callers can account for that.
    allpoint=np.array(pts);covered=np.zeros(len(pts),bool)
    from scipy.spatial import cKDTree
    kt=cKDTree(pts)
    for r in existing:
        if r['kind']!='panel' or abs(r['n'][2])>=.55:continue
        w,h=r['size'][:2];js=np.array(kt.query_ball_point(r['c'],np.hypot(w,h)/2+20.),int)
        if not len(js):continue
        q=(pts[js]-r['c'])@np.array([r['u'],r['v'],r['n']]).T;good=(abs(q[:,0])<=w/2-1)&(abs(q[:,1])<=h/2-1)&(abs(q[:,2])<=13.)
        covered[js[good]]=True
    ranked=sorted(byhit,key=lambda k:(-sum(not covered[j] for j in byhit[k]),k))
    for key in ranked[:100]:
        jj=np.array(byhit[key],int);jj=jj[~covered[jj]]
        if len(jj)<2:continue
        ix=np.array(groups[key],int);norm=nn[ix[0]].copy();dist=(t[ix]-cen)@norm
        if np.ptp(dist)>36.:continue
        # Recess the one-sided face along the actual measured plane variance.
        if (eye.mean(0)-t[ix].mean((0,1)))@norm<0.:norm=-norm;dist=-dist
        c=cen+norm*(np.min(dist)-.45);u=unit(np.cross([0.,0.,1.],norm));v=np.cross(norm,u)
        uv=(t[ix]-c)@np.array([u,v]).T;shape=union_all(trpolys(uv),grid_size=.03)
        if shape.is_empty:continue
        # The complete new plate lies outside the owned region. Shared seams
        # are never duplicated; source topology and original apertures remain.
        cut=_roi_polygon(shape.bounds,c,u,v,np.array([roi[0]-[3.,3.,3.],roi[1]+[3.,3.,3.]]))
        if not cut.is_empty:shape=shape.difference(cut)
        if not shape.is_empty:shape=shape.intersection(_roi_polygon(shape.bounds,c,u,v,band))
        if shape.is_empty:continue
        gcount+=1;xy=(pts[jj]-c)@np.array([u,v]).T
        for poly in sorted(polygons(shape),key=lambda g:-g.area)[:18]:
            if poly.area<24000:continue
            rs=_aligned(poly)
            if not rs:continue
            for x,y,X,Y in rs:
                w=X-x;h=Y-y
                if w*h<24000 or min(w,h)<50:continue
                js=jj[(xy[:,0]>=x)&(xy[:,0]<=X)&(xy[:,1]>=y)&(xy[:,1]<=Y)]
                if len(js)<2:continue
                pos=c+.5*((X+x)*u+(Y+y)*v);sig=sha256(np.round(np.r_[pos,u,v,w,h],4).tobytes()+key[3].encode()).hexdigest()[:24]
                r={'id':'halo-'+sig,'kind':'panel','role':'scenery','owner':'target','outside_owned_support':True,'c':pos.tolist(),'u':u.tolist(),'v':v.tolist(),'n':norm.tolist(),'size':[w,h,0.],'material':mats[o[ix[0]]],'source':sorted({names[o[k]] for k in ix})[:24],
                   'evidence':'Original continuous upright envelope seen from measured playable eyes, charged to the sector; conservative source footprint retains openings.','source_eye_samples':len(js),'priority':0.}
                res.append((r,js))
    # Maximize non-overlapping, unique externally visible *known* evidence.
    chosen=[];taken=np.array(covered)
    while len(chosen)<slots and res:
        gains=[sum(~taken[js]) for _,js in res];i=int(np.argmax(gains))
        if gains[i]<2:break
        r,j=res.pop(i);chosen.append(r);taken[j]=True
    return chosen,{'known_play_eyes':len(eye),'outside_facade_hits':len(pts),'max_boundary_support_distance_xy_cm':round(distance,2),'max_boundary_support_distance_z_cm':round(vertical,2),'distant_scenery_not_debited_to_sector':distant,'paid_native_context_pair_sha256':paid_pin,'observations_already_satisfied_or_occluded_by_paid_native_exterior':paid_blocked,'already_covered_by_measured_funded_outside_proposals':int(covered.sum()),'new_unique_observed_source_hits':int(taken.sum()-covered.sum()),'source_plane_groups_examined':gcount,'limitations':'Finite, source-only player rays; missing/source-transparent models are not synthesized or used as solids. Other map locations not optimized or certified.'}

def propose(plan,detail,survey,world=None,maximum=36,native=None,meshes=None,pin=None,elected_cap=None,paid_context=None,paid_context_pin=None,landmark_types=None,landmark_photos=()):
    if type(maximum)is not int or not 1<=maximum<=80:raise ValueError("Use 1..80 individually funded surroundings props.")
    rows=plan['items'];cap=min(plan['sector_cap'],elected_cap if elected_cap is not None else plan['sector_cap']);reserve=min(maximum,max(1,cap//10));free=max(0,cap-len(rows))
    if len(rows)>cap:raise ValueError('Existing draft is larger than the elected budget.')
    reclaimed=duplicate_slots(rows,reserve);duplicates=set(reclaimed);actual={}
    if native is not None:
        if not pin or meshes is None:raise ValueError("Surroundings need the exact original native pair digest and mesh bundle.")
        from .sector_unseen import unobserved
        invisible,actual=unobserved(rows,detail,survey,native,meshes,pin,excluded=reclaimed)
        reclaimed+=invisible
    n=min(reserve,free+len(reclaimed))
    outside=world.get('outside_context',[]) if world else []
    groups=[];analog_report={};budget_for_analogs=0
    if landmark_types:
        from .sector_source_landmarks import proposals
        from .ugc_project import read_saved_pair
        occupied=[]
        if paid_context or native:
            from .game_space import TRANSFORM
            src=paid_context if paid_context else native
            raw,_,_=read_saved_pair(src,expected_pair=paid_context_pin if paid_context else pin)
            for obj in raw['objects']:
                if obj['objectId'] in {15002,15004,15005,15006,15007,15008,15028,15030,15038,15040,16142}:occupied.append(obj[TRANSFORM]['translation'])
        groups,analog_report=proposals(detail,survey,landmark_types,landmark_photos,occupied)
        budget_for_analogs=min(sum(map(len,groups)),max(0,n//3))
    if n-budget_for_analogs:halo,stats=offers(detail,survey,np.asarray(plan['roi_cm']).reshape(2,3),n-budget_for_analogs,outside,paid_pair=paid_context,meshes=meshes,paid_pin=paid_context_pin)
    else:halo,stats=[],{}
    walls_count=len(halo);spent=0
    for group in groups:
        if spent+len(group)<=budget_for_analogs and len(halo)+len(group)<=n:
            halo.extend(group);spent+=len(group)
    use=set(reclaimed[:max(0,len(halo)-free)]);final=[r for i,r in enumerate(rows) if i not in use]+halo
    if len(final)>cap:raise AssertionError("Surroundings expanded budget.")
    report={'schema':'pugc.owned-view-surroundings/1','local_native_records_before':len(rows),'elected_scope':'optional visual supports outside the marked playable crop; each is CHARGED to the same local object budget, not free background','local_native_records_after':len(final),'firm_local_cap':cap,'newly_occupied_outside_supports':walls_count,'approved_type_analogue_stock_records':spent,'source_landmark_evidence':analog_report,'previously_unused_slots_spent':min(len(halo),free),'locally_overlapped_faces_replaced':len(use&duplicates),'locally_unseen_nonbody_faces_replaced':len(use-duplicates),'actual_occlusion':actual,'replaced_ids':[rows[i]['id'] for i in sorted(use)],'fixed_shared_unchanged':True,**stats}
    return {**plan,'items':final,'sector_roles':dict(Counter(r['role'] for r in final)),'owned_surroundings':report},report
