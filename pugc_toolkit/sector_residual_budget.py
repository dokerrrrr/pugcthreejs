"""Budget only for original, still-missing playable structure. Evaluate the *saved*
native surface, including its already paid exterior. Recover conservative large
sheets from source triangles, not screen rectangles or examiner viewpoints."""
from collections import Counter,defaultdict
from hashlib import sha256
import numpy as np
from scipy.spatial import cKDTree
from shapely import STRtree,points,polygons as tris,union_all,box
from .sector_refine_witness import incidence
from .sector_continuity import appearance_only,_roi_polygon,_aligned
from .sector_surface import polygons,basis

def project(T,N,P,PN,K):
    """Measured triangles near original target point with compatible normals.
    Absolute missing and premature geometry are distinct; a surplus is not
    subtracted from a hole. A side depth test is not full gameplay collision."""
    axis=np.argmax(abs(PN),axis=1);known=np.zeros(len(P),bool);closest=np.full(len(P),-1,int);offs=np.full(len(P),np.inf)
    for ax in range(3):
        uv=[j for j in range(3) if j!=ax];ind=np.flatnonzero(axis==ax);jj=np.flatnonzero(abs(N[:,ax])>.30)
        if not len(ind) or not len(jj):continue
        index=STRtree(tris(T[jj][:,:,uv]));block=3000
        for off in range(0,len(ind),block):
            idx=ind[off:off+block];pi,ti=index.query(points(P[idx][:,uv]),predicate='intersects');pi=idx[pi];ti=jj[ti]
            orient=np.abs((N[ti]*PN[pi]).sum(1))>.76;pi=pi[orient];ti=ti[orient]
            if not len(pi):continue
            delta=((T[ti,0]-P[pi])*N[ti]).sum(1)/N[ti,ax];dist=np.abs(delta)
            order=np.lexsort((ti,dist,pi));q=order[np.r_[True,pi[order][1:]!=pi[order][:-1]]]
            closest[pi[q]]=ti[q];offs[pi[q]]=dist[q];known[pi[q]]=dist[q]<=np.choose(np.minimum(K[pi[q]],2),[18.,28.,38.])
    return known,closest,offs

def residual_rows(ref,roi,P,PN,K,unmet):
    from .sector_refine_sheets import collect
    from .sector_prop_identity import origin_parts,structural_parts
    t,N,A,own,labels,mats=collect(ref,roi,context=28.);orig,_=origin_parts(ref);eligible_classes,_=structural_parts(ref,labels)
    good_mat=np.array([not appearance_only(m) and not any(x in m.casefold() for x in ('glass','grate','fence','railing','tools/','skybox/','decal','ivy','leaves')) for k,m in zip(labels,mats)])&eligible_classes
    use=good_mat[own];t,N,A,own=t[use],N[use],A[use],own[use]
    if not len(t):return [],{}
    ii=np.flatnonzero(unmet);_,src,ed=project(t,N,P[ii],PN[ii],K[ii]);ok=(src>=0)&(ed<2.3);ii=ii[ok];src=src[ok]
    if not len(ii):return [],{}
    ob=roi.mean(0);c=t.mean(1);ns=N.copy();axis=np.argmax(abs(ns),axis=1);ns*=np.where(ns[np.arange(len(ns)),axis]<0.,-1.,1.)[:,None];keys=[]
    for i in range(len(t)):
        n=ns[i];keys.append((mats[own[i]],*np.around(n,1),int(round(((c[i]-ob)@n)/10.))))
    groups=defaultdict(list);wanted=Counter(keys[j] for j in src)
    for j,k in enumerate(keys):
        if k in wanted:groups[k].append(j)
    out=[];seen=set();charts=0
    for k,_ in wanted.most_common(260):
        idx=np.array(groups[k]);ar=A[idx];normal=np.average(ns[idx],axis=0,weights=ar);normal/=np.linalg.norm(normal);ctr=np.average(c[idx],axis=0,weights=ar)
        if normal[2]<-.55:normal=-normal
        z=(t[idx]-ctr)@normal;ii0=idx[(np.max(abs(z),axis=1)<(8.8 if abs(normal[2])>.6 else 6.8))&((ns[idx]@normal)>.965)]
        if not len(ii0) or A[ii0].sum()<13000:continue
        U,V=basis(normal);pr=(t[ii0]-ctr)@np.stack([U,V],axis=1);poly=union_all(tris(pr),grid_size=.06)
        if poly.is_empty:continue
        clip=_roi_polygon(poly.bounds,ctr,U,V,roi)
        if clip.is_empty:continue
        charts+=1
        for p in polygons(poly.intersection(clip)):
            if p.area<13000:continue
            # Keep rectangular openings and true concavities; offer the actual
            # whole envelope when rectangular, otherwise large inscribed pieces.
            seg=np.diff(np.asarray(p.minimum_rotated_rectangle.exterior.coords),axis=0);edge=seg[np.argmax((seg*seg).sum(1))];angle=np.arctan2(*edge[::-1])%(np.pi/2)
            from shapely.affinity import affine_transform
            for ang in ({0.,round(float(angle),8)} if .005<angle<1.565 else {0.}):
                co,si=np.cos(ang),np.sin(ang);xaxis=co*U+si*V;yaxis=-si*U+co*V
                shape=affine_transform(p,[co,si,-si,co,0.,0.]);safe=shape.buffer(.075,join_style='mitre')
                rects=[shape.bounds] if safe.covers(box(*shape.bounds)) else _aligned(shape)
                for l,b,r,h in rects:
                    if min(r-l,h-b)<38 or (r-l)*(h-b)<13500 or not safe.covers(box(l,b,r,h)):continue
                    C=ctr+xaxis*((r+l)/2)+yaxis*((h+b)/2);q=np.array([*C,*normal,r-l,h-b]);token=sha256((str(np.round(q,1))+k[0]).encode()).hexdigest()[:20]
                    if token in seen:continue
                    seen.add(token);out.append(dict(id='need-'+token,kind='panel',role='floor' if normal[2]>.58 else 'wall',owner='target',force=False,minimum=False,c=C.tolist(),u=xaxis.tolist(),v=yaxis.tolist(),n=normal.tolist(),size=[r-l,h-b,0.],material=k[0],source=sorted({labels[own[j]] for j in ii0})[:24],source_demand=True,original_families=sorted({orig[labels[own[j]]][0] for j in ii0}),evidence='Large connected source-supported rectangle; original holes remain. Selected against separately charged actual saved native meshes, without examiner cameras.'))
    return out,{'source_charts':charts,'source_supported_rectangles':len(out),'unmet_points_with_exact_original_structural_face':len(ii)}

def invest(plan,ref,world,pool,paid,pin,meshes,cap,domains=()):
    from .sector_audit import _native
    from .sector_audit_geometry import make_frame
    roi=np.array(plan['roi_cm'],float).reshape(2,3);P=pool['points'];PN=pool['normals'];K=pool['kinds']
    stats={'available_slots':cap-len(plan['items']),'paid_native_pair_sha256':pin,'exterior_records_preserved':len(world.get('outside_context',[]))}
    if not len(P) or len(plan['items'])>=cap:return plan,{**stats,'purchased':0,'reason':'No unfunded local slots or no original observations.'}
    frame=make_frame(ref,(roi[0]-46,roi[1]+46),'game');mesh,identity=_native(paid,meshes,frame,pin);known,_,_=project(mesh.triangles,mesh.normals,P,PN,K);unmet=~known
    # Optional economic decoration is never refilled with the exact same
    # sub-triangle ornaments that the author explicitly simplified.
    for C,B,lo,hi in domains:
        q=(P-C)@B;unmet&=~np.all((q>=lo-12)&(q<=hi+12),1)
    rows,rep=residual_rows(ref,roi,P,PN,K,unmet);current={r['id'] for r in plan['items']};stack=[]
    for r in rows+[r for r in pool['rows'] if r.get('budget_cell') is None and r.get('kind')=='panel' and r.get('role') in ('floor','wall') and 'span_depth_cm' not in r and not r.get('simple_nonplayable')]:
        if r['id'] in current or np.prod(r['size'][:2])<15000:continue
        current.add(r['id']);stack.append(r)
    tree=cKDTree(P);hits=[incidence(r,P,PN,tree,K) for r in stack];allowed=unmet.copy();w=np.array([2.5,2.3,.7,1.05,1.35])[K]*np.clip(pool['frequency'],1,2);selected=[];proof=[]
    for j in range(min(48,cap-len(plan['items']))):
        scores=[];counts=[]
        for r,h in zip(stack,hits):
            new=h[allowed[h]];counts.append(len(new))
            # A little overlap is useful, but do not create gratuitous
            # coincident skin across an otherwise correct wall or floor.
            share=len(new)/max(1,len(h));ar=np.prod(r['size'][:2])
            scores.append(float(w[new].sum()*min(1.,share/.31)*min(1.25,max(.85,(ar/135000)**.09))) if len(new)>=3 and share>=.15 else 0.)
        if not scores:break
        i=int(np.argmax(scores))
        if scores[i]<4.:break
        r=stack[i];h=hits[i];new=h[allowed[h]];allowed[new]=False;selected.append(r)
        proof.append({'id':r['id'],'original_material':r['material'],'area_m2':round(np.prod(r['size'][:2])/10000.,3),'new_positive_witnesses':len(new),'walk_and_near_body':int((K[new]<2).sum())})
    return {**plan,'items':plan['items']+selected},{**stats,**rep,'purchased':len(selected),'rows':proof,'known_missing_samples_before':int(unmet.sum()),'positive_missing_samples_supported_by_new_ideal_faces':int((unmet&~allowed).sum()),'limitation':'Purchasing estimates use source observations. Absolute first-hit missing/extra and appearance on the resulting saved native mesh are assessed separately.'}
