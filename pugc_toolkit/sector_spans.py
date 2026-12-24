"""Whole-wall backing from a continuous projected family of real opaque faces.
Doors remain rings in the union; no convex hull, closing filter or image inpaint.
The rear plane can pass behind shallow, measured overlapping architecture.
"""
from collections import Counter,defaultdict
import math
from hashlib import sha256
import numpy as np
from shapely import STRtree, box, polygons as triangles, union_all, make_valid, area, intersection
from shapely.affinity import affine_transform
from scipy.spatial import cKDTree
from .sector_surface import basis,unit,polygons
from .sector_continuity import _roi_polygon,alternatives,appearance_only
from .sector_backing import _nongame

def family(m):
    s=m.lower()
    if _nongame(s) or s.startswith(("tools/","skybox/","trigger/")):return None
    if any(k in s for k in ('wood','plank','timber','door','shutter')):return 'woodwork'
    if any(k in s for k in ('metal','steel','pipe','wire','cable','chain','sign','carpet')):return None
    if any(k in s for k in ('plaster','stone','brick','concrete','stucco','cement','mason','facade','wall','architect','paint','render','adobe')):return 'wall shell'
    if any(k in s for k in ('road','pave','asphalt','floor','sand','dirt','tile','ground','pavement','street')):return 'walk shell'
    # Unknown opaque finishes are never pooled with a differently named finish.
    return str(m)

def proposals(tri,N,A,owner,labels,mats,roi):
    groups=defaultdict(list);origin=roi.mean(0);fam=[family(m) for m in mats]
    within=np.all(tri.max(1)>=roi[0]-.1,1)&np.all(tri.min(1)<=roi[1]+.1,1)
    # Restrict to substantial opaque roughly planar architectural surfaces.
    for i in np.flatnonzero(within&(A>=32.)):
        f=fam[owner[i]]
        if f is None:continue
        n=N[i];az=math.atan2(n[1],n[0]);vertical=abs(n[2])<.32
        if vertical:
            t=int(np.round(az/(np.pi/36)))%72
            k=('wall',t,f)
        elif n[2]>.91:
            # Sloped/curved floors keep their exact detailed proposals; do not
            # flatten a walking ramp into a broad level plane.
            px,py=np.rint(n[:2]/.03).astype(int);k=('floor',int(px),int(py),f)
        else:continue
        groups[k].append(i)
    out=[];seen={};components=0
    for key,idx in groups.items():
        ix=np.array(idx,int)
        if A[ix].sum()<65000:continue
        if key[0]=='wall':
            angle=key[1]*np.pi/36;normal=np.array([np.cos(angle),np.sin(angle),0.])
            # Refine the major direction on actual measured normals while keeping
            # it exactly vertical, not tilted by bevelled ornament.
            nw=np.average(N[ix],axis=0,weights=A[ix]);normal=unit(np.r_[nw[:2],0.]);band=72.
        else:normal=unit(np.average(N[ix],axis=0,weights=A[ix]));band=18.
        U,V=basis(normal);local=tri[ix]-origin;depth=local@normal
        # A roof-side or ground-detail shared with another depth cluster cannot
        # be borrowed across an arbitrary gap. Two phase offsets prevent a bin
        # boundary from bisecting one shallow wall.
        dd=depth.mean(1)
        for phase in (0.,band*.5):
            bins=np.floor((dd+phase)/band).astype(np.int32);order=np.argsort(bins,kind="stable")
            for J in np.split(order,np.where(np.diff(bins[order]))[0]+1):
                if A[ix[J]].sum()<65000:continue
                lower=(bins[J[0]]*band-phase);keep=(depth[J].min(1)>=lower-2.)&(depth[J].max(1)<=lower+band+2.)
                J=J[keep]
                if not len(J) or A[ix[J]].sum()<65000:continue
                ps=triangles(np.stack((local[J]@U,local[J]@V),axis=-1));parts=ix[J]
                poly=union_all(ps,grid_size=.12)
                if not poly.is_valid:poly=make_valid(poly)
                if poly.is_empty:continue
                lookup=STRtree(ps);anchor=origin+float(np.median(dd[J]))*normal
                clip=_roi_polygon(poly.bounds,anchor,U,V,roi)
                if clip.is_empty:continue
                for comp in polygons(poly.intersection(clip)):
                    if comp.area<65000:continue
                    components+=1
                    # Small secondary subdivisions are available already as exact
                    # proposals. Macro alternatives must earn at least 7 m²/slot.
                    from .sector_rect_cover import cover
                    layout=cover(comp,min_width=22.,min_area=3500.)
                    opts=[]
                    if layout:
                        rc,rs,rects,report=layout
                        if len(rects)<=14 and report["covered_domain_area_cm2"]>=.78*comp.area:
                            gid=sha256(comp.normalize().wkb+np.round(np.r_[normal,lower],3).tobytes()).hexdigest()[:20]
                            for rr in rects:
                                ff=affine_transform(box(*rr),[rc,-rs,rs,rc,0.,0.])
                                opts.append((rc,rs,rr,ff,gid,len(rects)))
                    opts.extend((*o,None,0) for o in alternatives(comp))
                    for ca,sa,(x,y,X,Y),foot,gid,group_n in opts:
                        if not gid and (min(X-x,Y-y)<70 or (X-x)*(Y-y)<70000):continue
                        idx2=lookup.query(foot,predicate="intersects");aa=area(intersection(ps[idx2],foot))
                        pos=idx2[aa>.5];weights=aa[aa>.5]
                        if not len(pos):continue
                        depths=depth[J[pos]];lo=float(depths.min());hi=float(depths.max())
                        if hi-lo>band+4.:continue
                        # Behind ALL contributing mesh vertices in this patch:
                        # greater signed depression is acceptable only for visual
                        # cover, not claimed as a physically exact face.
                        u,v=ca*U+sa*V,-sa*U+ca*V;ctr=origin+lo*normal+.5*((x+X)*u+(y+Y)*v)
                        corners=ctr+np.array([[-(X-x)/2,-(Y-y)/2],[(X-x)/2,-(Y-y)/2],[(X-x)/2,(Y-y)/2],[-(X-x)/2,(Y-y)/2]])@np.stack((u,v))
                        if np.any(corners<roi[0]-.15) or np.any(corners>roi[1]+.15):continue
                        by=Counter()
                        for who,w in zip(owner[parts[pos]],weights):by[int(who)]+=float(w)
                        ranked=by.most_common(12); mat=mats[ranked[0][0]]
                        ident=tuple(np.round(np.r_[ctr,u,v,X-x,Y-y],1))
                        member={"id":gid,"count":group_n} if gid else None
                        if ident in seen:
                            if member and member not in out[seen[ident]].get("span_layouts",[]):out[seen[ident]].setdefault("span_layouts",[]).append(member)
                            continue
                        seen[ident]=len(out);out.append(dict(kind='panel',role=key[0],c=ctr.tolist(),u=u.tolist(),v=v.tolist(),n=normal.tolist(),size=[float(X-x),float(Y-y),0.],material=mat,source=[labels[k] for k,_ in ranked],evidence="continuous rear sheet behind measured opaque architecture; real projected openings retained",span_depth_cm=round(hi-lo,3),**({"span_layouts":[member]} if member else {}),priority=0.))
                        if len(out)>5000:raise ValueError("More than 5,000 macro spans; narrow the crop.")
    return out,components

def graded_select(rows,protected,pt,N,kind,freq,cap):
    from .sector_refine_witness import incidence
    from scipy.sparse import csr_matrix
    tree=cKDTree(pt);ids=[];qualities=[]
    for r in rows:
        strict=incidence(r,pt,N,tree,kind)
        if 'span_depth_cm' not in r:
            ids.append(strict);qualities.append(np.ones(len(strict)));continue
        c=np.asarray(r["c"]);B=np.array([r[k] for k in ("u","v","n")]);w,h=r['size'][:2];z=r['span_depth_cm']
        cand=np.asarray(tree.query_ball_point(c,np.hypot(np.hypot(w/2,h/2),z+12)+4),int)
        q=(pt[cand]-c)@B.T;nn=N[cand]@B[2]
        yes=(abs(q[:,0])<=w/2+1.)&(abs(q[:,1])<=h/2+1.)&(q[:,2]>=-4)&(q[:,2]<=z+4.)&(nn>.79)
        cid=cand[yes];scores=np.clip(1.-np.maximum(0,q[yes,2]-8.)/120.,.38,1.)
        sc=dict(zip(cid,scores));sc.update(dict.fromkeys(strict,1.));ids.append(np.array(list(sc),int));qualities.append(np.array(list(sc.values()),float))
    weights=np.zeros(len(pt));shares=(.29,.18,.23,.09,.21) if np.any(kind==4) else (.34,.23,.25,.18) if np.any(kind==3) else (.39,.28,.33)
    for k,s in enumerate(shares):
        mask=kind==k
        if mask.any():weights[mask]=s*freq[mask]/freq[mask].sum()
    starts=np.r_[0,np.cumsum([len(x) for x in ids])];flat=np.concatenate(ids);val=np.concatenate(qualities)
    if len(flat)>9000000:raise ValueError("Too many visible point to span relations; narrow the crop.")
    M=csr_matrix((val,flat,starts),shape=(len(rows),len(pt))).T.tocsr()
    scores=np.array([np.sum(weights[i]*v) for i,v in zip(ids,qualities)]);current=np.zeros(len(pt));chosen=np.array(protected,bool)
    def take(j):
        ip=ids[j];va=qualities[j]
        for i,new in zip(ip[va>current[ip]+1e-10],va[va>current[ip]+1e-10]):
            a,b=M.indptr[i:i+2];other=M.indices[a:b];vq=M.data[a:b]
            scores[other]-=weights[i]*(np.maximum(vq-current[i],0)-np.maximum(vq-new,0));current[i]=new
    for j in np.flatnonzero(chosen):take(j)
    if chosen.sum()>cap:raise ValueError("Protected placements exceed original cap.")
    groupmap=defaultdict(list);packages=[]
    for j,r in enumerate(rows):
        for g in r.get('span_layouts',[]):groupmap[(g['id'],g['count'])].append(j)
    for (g,n),js in groupmap.items():
        js=sorted(set(js))
        if not 2<=n<=14 or len(js)!=n:continue
        quality={}
        for j in js:
            for i,v in zip(ids[j],qualities[j]):quality[i]=max(v,quality.get(i,0.))
        if len(quality)<8:continue
        ii=np.array(list(quality),int);vv=np.array(list(quality.values()))
        packages.append((g,np.array(js,int),ii,vv))
    bundled=0
    while int(chosen.sum())<cap:
        eligible=np.flatnonzero(~chosen)
        if not len(eligible):break
        j=int(eligible[np.argmax(scores[eligible])])
        best=scores[j];batch=[j];free=cap-int(chosen.sum())
        for g,js,ii,vv in packages:
            unbought=js[~chosen[js]];cost=len(unbought)
            if not 1<=cost<=free:continue
            gain=float(np.sum(weights[ii]*np.maximum(0.,vv-current[ii])))
            # Measured positive cover only. Coherent completion receives a
            # bounded priority, not a blanket pad for an unobserved facade.
            utility=1.24*gain/cost
            if utility>best+1e-12:batch=unbought;best=utility
        if best<=1e-12:break
        if len(batch)>1:bundled+=1
        for k in batch:chosen[k]=True;take(k)
    return np.flatnonzero(chosen),{"eligible_complete_surface_layouts":len(packages),"multi_panel_bundle_choices":bundled,"candidate_rows":len(rows),"protected_records":int(np.sum(protected)),"available":[int((kind==k).sum()) for k in range(len(shares))],"covered_by_proposal":[int(((kind==k)&(current>.999)).sum()) for k in range(len(shares))],"partially_supported_by_recessed_spans":[int(((kind==k)&(current>0)&(current<=.999)).sum()) for k in range(len(shares))],"unused_sector_slots_no_positive_gain":cap-int(chosen.sum()),"limits":"Fractional recessed coverage is not equal-depth agreement. Review connected native voids, excess first hits, openings and actual textured renders; no collision or visual acceptance implied."}

def consolidate_source_parts(tri,N,A,owner,mats):
    """A corrugated continuous sheet is one measured surface, not one wall
    per triangle normal. Flatten only for proposals; all verification and play
    rays still use original vertices. Real projected holes remain holes.
    """
    flat=tri.copy();norm=N.copy();count=ntris=0;max_error=0.
    order=np.argsort(owner,kind='stable')
    for ix in np.split(order,np.flatnonzero(np.diff(owner[order]))+1):
        if not 4<=len(ix)<=9000 or A[ix].sum()<13000. or family(mats[owner[ix[0]]]) is None:continue
        t=tri[ix];a=A[ix];c=np.average(t.mean(1),axis=0,weights=a)
        v=t.reshape(-1,3)-c;w=np.repeat(a,3);cov=(v.T*w)@v/w.sum()
        _,eig=np.linalg.eigh(cov);n=eig[:,0]
        avg=np.average(N[ix],axis=0,weights=a)
        if np.dot(avg,n)<0:n=-n
        if avg@n<.91 or np.average((N[ix]@n)>.79,weights=a)<.96:continue
        d=(t-c)@n;span=float(np.ptp(d));horizontal=abs(n[2])>.79
        # Horizontals need tighter limits for first-hit and standing support;
        # a curved roof, folded shell, ramp change or genuine turn is not flat.
        if span<.08 or span>(13. if horizontal else 43.):continue
        U,V=basis(n);px=np.ptp(v@U);py=np.ptp(v@V)
        if min(px,py)<37. or span>min(px,py)*(.07 if horizontal else .12):continue
        back=float(np.quantile(d,.45)) if horizontal else float(d.min())
        flat[ix]=t-(d-back)[:,:,None]*n;norm[ix]=n
        count+=1;ntris+=len(ix);max_error=max(max_error,float(np.max(abs(d-back))))
    return flat,norm,{"measured_near_planar_parts":count,"triangles_reclassified_as_continuous":ntris,"max_proposal_only_residual_cm":round(max_error,3),"evaluation_uses_unmodified_triangles":True}

def restore_observed_remainders(rows,chosen,cap):
    """Use spare slots (not a quota to fill) for whole-plan, source-observed
    material that would otherwise be left uncovered by the local sampled eyes.
    Reject cells already represented by a larger wall, including its small
    supported overlap. Never borrow a global seam or erase a selected row.
    """
    keep=set(map(int,chosen));added=[];dups=0
    if len(keep)>=cap:return np.asarray(sorted(keep),int),{'restored_visible_remainders':0,'rejected_redundant_original_footprints':0}
    C=np.array([r['c'] for r in rows]);B=np.array([[r[k] for k in ('u','v','n')] for r in rows]);sz=np.array([r['size'] for r in rows])/2
    rad=np.linalg.norm(sz,axis=1);pan=np.array([r['kind']=='panel' for r in rows]);bits=np.zeros(len(rows),bool);bits[list(keep)]=True
    ticks=np.array([-.965,-.72,-.37,0,.37,.72,.965]);U,V=np.meshgrid(ticks,ticks);uv=np.c_[U.ravel(),V.ravel()]
    for j,r in enumerate(rows):
        if len(keep)>=cap:break
        if bits[j] or not pan[j] or 'budget_cell' not in r or not r.get('source'):continue
        if r.get('seen',0)<=0 and float(r.get('play_overlap_cm2',0))<=0 and not str(r.get('evidence','')).startswith('walkable_footprint_intersected'):continue
        # A positive, bounded, original row: its finite global line-of-sight
        # evidence did not disappear just because the local camera set missed it.
        q=C[j]+(uv*sz[j,:2])@B[j,:2];hit=np.zeros(len(q),bool)
        dist=np.linalg.norm(C-C[j],axis=1);use=np.flatnonzero(bits&(dist<=rad+rad[j]+28.))
        for k in use:
            a=(q-C[k])@B[k].T;nn=abs(B[k]@B[j,2])
            if pan[k]:
                if nn[2]<.86:continue
                good=(abs(a[:,2])<=14.)&(abs(a[:,0])<=sz[k,0]+2)&(abs(a[:,1])<=sz[k,1]+2)
            else:good=np.all(abs(a)<=sz[k]+3,1)&np.any((abs(abs(a)-sz[k])<=14)&(nn>.86),1)
            hit|=good
            if hit.all():break
        missing=~hit
        # A minor ragged edge is not worth reinstating an old tile. A whole
        # exposed strip or consolidated footprint is. No compensating blanket.
        if missing.sum()<8 or (4*sz[j,0]*sz[j,1])*missing.mean()<1400.:
            dups+=1;continue
        keep.add(j);bits[j]=True;added.append(j)
    return np.asarray(sorted(keep),int),{'restored_visible_remainders':len(added),'rejected_redundant_original_footprints':dups}
