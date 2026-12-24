"""Inscribed structural solids and backing certificates. Never infer a filled
hull from a few visible faces. The Source adapter requires an exact matched BSP;
the mesh path accepts only closed convex parts whose boundary is the actual mesh.
"""
from collections import Counter
from itertools import combinations
from pathlib import Path
from hashlib import sha256
import math
import numpy as np
from .sector_continuity import appearance_only

def _vertices(planes):
    """Intersections must satisfy *every* inward test, including bevels."""
    p=np.unique(np.round(planes,7),axis=0)
    if not 4<=len(p)<=30:return np.empty((0,3))
    k=np.asarray(list(combinations(range(len(p)),3)))
    M=p[k,:3];b=p[k,3];det=np.linalg.det(M);ok=abs(det)>1e-7
    if not ok.any():return np.empty((0,3))
    v=np.linalg.solve(M[ok],b[ok,:,None])[:,:,0];v=v[(v@p[:,:3].T<=p[:,3]+.035).all(1)]
    return np.unique(np.round(v,6),axis=0)

def _box(p,v):
    if len(v)<4:return
    angles={0.}
    for n in p[:,:3]:
        if abs(n[2])<.02:angles.add(round(math.atan2(n[1],n[0])%(math.pi/2),6))
    best=None
    for a in sorted(angles)[:16]:
        c,s=math.cos(a),math.sin(a);B=np.array([[c,s,0],[-s,c,0],[0,0,1.]])
        q=v@B.T;l,h=q.min(0),q.max(0);o=((l+h)/2)@B;w=(h-l)/2
        n=p[:,:3];support=abs(n@B.T)@w
        if min(w)<5. or max(w)>5500:continue
        ratio=min(1.,float(np.min((p[:,3]-n@o-.02)/np.maximum(support,1e-9))))
        if ratio<.985:
            # A bevel on a thin cross-section must not halve a long wall.
            # Maximize the product of three independently variable half-extents
            # in a convex six-variable program (shift of center + dimensions).
            from scipy.optimize import minimize,LinearConstraint
            L=(n@B.T)*w;rhs=p[:,3]-n@o-.025
            A=np.column_stack((L,abs(L)))
            start=np.r_[np.zeros(3),np.full(3,max(.015,min(.97,ratio*.99)))]
            opt=minimize(lambda z:-np.log(z[3:]).sum(),start,jac=lambda z:np.r_[np.zeros(3),-1/z[3:]],
                constraints=[LinearConstraint(A,-np.inf,rhs)],bounds=[(-1.,1.)]*3+[(.005,1.)]*3,
                method="SLSQP",options={"maxiter":50,"ftol":1e-8})
            if np.any(A@opt.x>rhs+.005) or not np.isfinite(opt.x).all():continue
            o=o+(opt.x[:3]*w)@B;w=w*opt.x[3:]
        else:w=w*ratio
        vol=float(np.prod(w));surface=8*(w[0]*w[1]+w[0]*w[2]+w[1]*w[2])
        if min(w)<5.05 or surface<16000:continue
        if best is None or vol>best[0]:best=(vol,o,B,2*w)
    return best

def _nongame(m):
    text=m.lower()
    return appearance_only(text) or any(s in text for s in ('glass','grate','fence','chainlink','water','areaportal','skybox','trigger','playerclip','clip_player'))

def bsp_solids(path,ref,roi):
    import struct
    from .refvbsp import _Bsp,_materials
    from .sector_audit_geometry import make_frame
    path=Path(path);src=ref.get('source',{});frame=make_frame(ref,roi,'game')
    if path.suffix.lower()!='.bsp' or not path.is_file() or path.stat().st_size>1_073_741_824:raise ValueError("Supply a regular bounded original Source 1 BSP, not a model or collision approximation.")
    with path.open('rb') as stream:
        dig=sha256()
        for chunk in iter(lambda:stream.read(1<<20),b''):dig.update(chunk)
        if dig.hexdigest()!=src.get('sha256'):raise ValueError("Solid geometry must come from the exact source hash of the imported reference.")
        stream.seek(0);bsp=_Bsp(stream,path.stat().st_size);models=bsp.records(14,'<9f3i')
        nodes=bsp.records(5,'<3i6h2H2h');ver=bsp.lumps[10][2]
        if ver not in (0,1):raise ValueError("Unsupported Source leaf layout; do not guess solid ownership.")
        leaves=bsp.records(10,'<ihH6h4H2h'+('24B' if ver==0 else ''))
        leaves_to_brush=bsp.records(17,'<H');brushes=bsp.records(18,'<3i');sides=bsp.records(19,'<H3h');ps=bsp.records(1,'<4fi')
        ti=bsp.records(6,'<16f2i');mats=_materials(bsp)
        if not models.count or max(nodes.count,leaves.count,leaves_to_brush.count,brushes.count,sides.count,ps.count)>1_000_000:raise ValueError("Source solid record limit exceeded.")
        stack=[models.at(0)[9]];visited=set();world=set()
        while stack:
            nd=stack.pop()
            if nd in visited:continue
            visited.add(nd)
            if len(visited)>500000:raise ValueError("Source world leaf traversal exceeds limit.")
            if nd>=0:stack.extend(nodes.at(nd)[1:3]);continue
            leaf=leaves.at(-1-nd);first,n=leaf[11:13]
            if first+n>leaves_to_brush.count:raise ValueError("Invalid world leaf brush range.")
            for i in range(first,first+n):world.add(leaves_to_brush.at(i)[0])
        if len(world)>80000:raise ValueError("More than 80,000 source world brushes.")
        O=frame.source_to_game([0.,0.,0.]);bases=frame.source_to_game(np.eye(3))-O;scale=np.linalg.norm(bases[0]);B=bases/scale
        if not np.isfinite(scale) or scale<=0 or not np.allclose(B@B.T,np.eye(3),atol=1e-5):raise ValueError("Invalid source-to-game rigid alignment for solid volumes.")
        # Spatial prefilter from Source's six actual axial brush planes, never a
        # synthesized bounding box used as an occupancy certificate.
        roi_c=np.asarray([[x,y,z] for x in roi[:,0] for y in roi[:,1] for z in roi[:,2]])
        orig=(roi_c-O)@B.T/scale;sl,sh=orig.min(0),orig.max(0);out=[]
        for bid in sorted(world):
            start,n,contents=brushes.at(bid)
            if n<4 or n>24 or contents not in (1,1|0x08000000):continue
            if start<0 or start+n>sides.count:raise ValueError("Invalid convex brush side range.")
            pp=[];labels=[];skip=False
            for k in range(start,start+n):
                pn,tx,di,bevel=sides.at(k);plane=np.array(ps.at(pn)[:4])
                if not np.isfinite(plane).all() or abs(np.linalg.norm(plane[:3])-1.)>.002:skip=True;break
                pp.append(plane)
                if tx>=0 and not bevel:
                    info=ti.at(tx);j=info[-1]
                    if not 0<=j<len(mats):raise ValueError("Invalid source brush material.")
                    mat=mats[j][0]
                    if _nongame(mat):skip=True;break
                    if not mat.lower().startswith(('tools/','common/','skybox/')) and not info[-2] & (0x4|0x80):labels.append(mat)
                if di not in (0,-1):skip=True;break # reject referenced displacement; collision is not visible terrain
            if skip:continue
            p=np.array(pp);norm=p[:,:3];lo=[];hi=[]
            for ax in np.eye(3):
                plus=np.sum(abs(norm-ax),axis=1)<.0001;minus=np.sum(abs(norm+ax),axis=1)<.0001
                if not plus.any() or not minus.any():break
                hi.append(p[plus,3].min());lo.append(-p[minus,3].min())
            if len(hi)!=3 or np.any(lo>sh) or np.any(hi<sl):continue
            v=_vertices(p)
            if len(v)<4:continue
            verts=frame.source_to_game(v)
            # No invented end face on a crop boundary, and no borrowing a seam.
            # A backing may continue beneath a floor or across the crop; its new native box is clipped below.
            ng=norm@B;pg=np.c_[ng,p[:,3]*scale+ng@O]
            out.append((f'world-solid:{bid}',Counter(labels).most_common(1)[0][0] if labels else None,pg,verts))
        return out

def convex_mesh_solids(ref,roi):
    from scipy.spatial import ConvexHull,QhullError
    for part in ref['parts']:
        if _nongame(str(part['material'])):continue
        lo,hi=np.asarray(part['bounds_cm'])
        if min(hi-lo)<10 or np.any(lo<roi[0]-.05) or np.any(hi>roi[1]+.05) or not 4<=len(part['faces'])<=600:continue
        v,inv=np.unique(np.round(part['vertices_cm'],4),axis=0,return_inverse=True);f=inv[np.asarray(part['faces'],int)]
        if not 4<=len(v)<=300:continue
        edges=np.sort(np.vstack([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1)
        if not np.all(np.unique(edges,axis=0,return_counts=True)[1]==2):continue
        try:hull=ConvexHull(v)
        except QhullError:continue
        tri=v[f];ar=float(np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1).sum()/2)
        if abs(hull.area-ar)>max(.005*ar,2.):continue
        n=hull.equations[:,:3];d=-hull.equations[:,3];pr=np.unique(np.round(np.c_[n,d],5),axis=0)
        if not 4<=len(pr)<=30:continue
        # Every rendered triangle must lie on a real boundary plane, not a
        # concavity behind the convex hull or two disconnected shells.
        if not (np.min(np.max(abs(tri@pr[:,:3].T-pr[:,3]),axis=1),axis=1)<=.075).all():continue
        yield part['id'],part['material'],pr,v

def propose(solids,roi=None):
    rows=[];cert=[]
    for label,mat,p,v in solids:
        cert.append((label,p,v))
        cp=p;cv=v
        if roi is not None and (np.any(v<roi[0]-.05) or np.any(v>roi[1]+.05)):
            clip=np.vstack((np.c_[np.eye(3),roi[1]],np.c_[-np.eye(3),-roi[0]]))
            cp=np.vstack((p,clip));cv=_vertices(cp)
        fit=_box(cp,cv)
        if fit is None:continue
        _,c,B,size=fit
        rows.append(dict(kind='box',role='solid',c=c.tolist(),u=B[0].tolist(),v=B[1].tolist(),n=B[2].tolist(),size=size.tolist(),material=mat or "verified_opaque_structural_backing",source=[label],
         evidence="cuboid inscribed in a measured static convex solid, not a render-face envelope",certified_solid=True,brush_has_render_material=bool(mat),priority=0.))
    return rows,cert

def buried_depth(c,u,v,n,w,h,planes):
    """Allowance behind an actual visible face: all four back corners MUST
    remain inside the same measured volume. Unknown/unsupported returns zero.
    """
    corners=np.array(c)+np.array([[-w/2,-h/2],[w/2,-h/2],[w/2,h/2],[-w/2,h/2]])@np.stack((u,v))
    N=planes[:,:3];margin=planes[:,3]-np.max(corners@N.T,axis=0)
    if min(margin)<-.15:return 0.
    movement=-(N@n);inward=movement>1e-7
    return 0. if not inward.any() else max(0.,min(900.,float(np.min(np.maximum(0.,margin[inward])/movement[inward]))))

def certify_backing(rows,cert):
    if not cert:return rows,0
    boxes=np.asarray([[v.min(0),v.max(0)] for _,_,v in cert]);new=[];count=0
    for row in rows:
        if row['kind']!='panel' or row.get('owner')=='shared' or row.get('force'):new.append(row);continue
        c=np.array(row['c']);u,v,n=(np.array(row[k]) for k in ('u','v','n'));w,h=row['size'][:2]
        ix=np.flatnonzero(np.all(c>=boxes[:,0]-.2,axis=1)&np.all(c<=boxes[:,1]+.2,axis=1));best=None
        for i in ix:
            label,p,_=cert[i]
            for sign in (1,-1):
                d=buried_depth(c,u,v,sign*n,w,h,p)
                if d>=8. and (best is None or d>best[0]):best=(d,sign,label)
        if best:
            d,sign,label=best;row={**row,'backing_allowance_cm':round(d,3),'backing_certificate':label,'n':(n*sign).tolist(),'v':(v*sign).tolist()};count+=1
        new.append(row)
    return new,count

def annotate_faces(rows,points,normals):
    out=[]
    for r in rows:
        if r.get('certified_solid'):
            B=np.array([r[k] for k in ('u','v','n')]);q=(points-r['c'])@B.T;nn=abs(normals@B.T);s=np.array(r['size'])/2
            inside=np.all(abs(q)<=s+6.,axis=1);faces=[]
            for ax in range(3):
                for sign in (-1,1):
                    near=inside&(abs(q[:,ax]-sign*s[ax])<=12.)&(nn[:,ax]>.91)
                    if near.any():faces.append([ax,sign])
            r={**r,'observed_stock_faces':faces}
        elif r.get('kind')=='panel' and r.get('owner')!='shared' and not r.get('force'):
            r={**r,'check_backing_depth':True}
        out.append(r)
    return out

def filter_visible_boxes(rows,tri,N,owner,mats,survey,roi):
    """Never count a non-rendered collider as visible architecture on faith.
    Cast from real sampled walking ground to candidate front faces; measured
    sheets may hide any part, but early geometry in known open air rejects it.
    """
    from .sector_refine_witness import _known_floors,_spread
    from .sector_audit_geometry import packet_hits
    from .triangle_index import TriangleIndex
    from scipy.spatial import cKDTree
    if not rows:return [],{'unconfirmed_boxes':0,'volume_rejected_in_play_space':0}
    feet,_=_known_floors(survey["walkable"],tri,N,roi);eyes=_spread(feet,min(32,len(feet)))+[0,0,survey.get('eye_height_cm',150.)]
    tree=TriangleIndex(tri.reshape(-1,3),np.arange(3*len(tri)).reshape(-1,3))
    if not len(feet):return [],{'unconfirmed_boxes':len(rows),'volume_rejected_in_play_space':0}
    near_eyes=cKDTree(eyes);body=cKDTree(feet);visible=[];failed=blocked=0
    for row in rows:
        c=np.asarray(row['c']);B=np.array([row[k] for k in ('u','v','n')]);s=np.array(row['size'])/2
        near=body.query_ball_point(c,np.linalg.norm(s)+180.)
        if near:
            feet3=feet[near]
            # A genuine certified structural insertion must not occupy measured
            # standing space. Check shin/torso/head, with a small interior margin.
            if any(np.all(abs((feet3+[0,0,z]-c)@B.T)<s-3.,axis=1).any() for z in (28.,90.,160.)):
                blocked+=1;continue
        miss=match=0;hits=Counter()
        for k in np.atleast_1d(near_eyes.query(c,k=min(8,len(eyes)))[1]):
            eye=eyes[k];origin=(eye-c)@B.T;places=[]
            for ax in range(3):
                if abs(origin[ax])<=s[ax]+2.:continue
                uv=[j for j in range(3) if j!=ax]
                for a in (-.77,0,.77):
                    for b in (-.77,0.,.77):
                        xyz=np.zeros(3);xyz[ax]=np.sign(origin[ax])*s[ax];xyz[uv]=[s[uv[0]]*a,s[uv[1]]*b]
                        places.append(c+xyz@B)
            if not places:continue
            d=np.asarray(places)-eye;dist=np.linalg.norm(d,axis=1);dr=d/np.maximum(dist[:,None],1e-9)
            t,ix=packet_hits(tree,eye,dr,np.ones(len(d)),dist+18.,np.ones(len(d),bool))
            miss+=int((t>dist+16.).sum());good=(ix>=0)&(abs(t-dist)<=14.);match+=int(good.sum())
            hits.update(mats[owner[q]] for q in ix[good])
        if match>=3 and miss==0:
            row={**row,"visible_volume_probe_matches":match,"visible_volume_premature":miss}
            if hits:row["material"]=hits.most_common(1)[0][0]
            visible.append(row)
        else:failed+=1
    return visible,{"unconfirmed_boxes":failed,"volume_rejected_in_play_space":blocked}

def sampled_hidden_backings(rows,tri,N,survey,roi):
    """A second, empirical allowance for space not proven solid: every sampled
    side/back point must be occluded from all sampled walking eyes, and the entire
    candidate prism must miss every sampled standing body. Never an engine proof.
    """
    from scipy.spatial import cKDTree
    from .sector_refine_witness import _known_floors,_spread
    from .sector_audit_geometry import packet_hits
    from .triangle_index import TriangleIndex
    feet,_=_known_floors(survey["walkable"],tri,N,roi)
    if not len(feet):return rows,{"sampled_hidden_panels":0,"sampled_visibility_eyes":0}
    ground=_spread(feet,min(16,len(feet)))
    eyes=np.vstack((ground+[0,0,survey.get("eye_height_cm",150.)],ground+[0,0,82.]))
    tree=TriangleIndex(tri.reshape(-1,3),np.arange(3*len(tri)).reshape(-1,3))
    body=cKDTree(feet);probes=[];keys=[];bundle={};depths=(9.,24.,54.)
    for j,r in enumerate(rows):
        if not r.get("check_backing_depth") or r.get("backing_certificate") or r.get('relief_proxy'):continue
        B=np.array([r[k] for k in ('u','v','n')]);c=np.array(r['c']);w,h=r['size'][:2]
        # Do not extrapolate a sparse sample across a several-metre-wide unseen
        # facade. Established large backings stay eligible via true solid proof.
        if max(w,h)>1500:continue
        uv=np.array([(a*w/2,b*h/2) for a,b in ((-.98,-.98),(.98,-.98),(.98,.98),(-.98,.98),(0,0),(0,-.98),(0,.98),(-.98,0),(.98,0))])
        face=c+uv@B[:2]
        nearby=body.query_ball_point(c,np.hypot(w/2,h/2)+265.);fp=feet[nearby] if nearby else np.empty((0,3))
        for sign in (1,-1):
            label=(j,sign);bundle[label]=[]
            for k,d in enumerate(depths):
                mid=c-sign*d/2*B[2];extent=np.array([w/2,h/2,d/2])
                # Minkowski projection of a 60x60x180 cm standing box. Do not
                # reject tangency with the supporting floor at the sole.
                pad=abs(B)@np.array([30,30,90.]);mc=abs((fp+[0,0,90]-mid)@B.T)
                if len(fp) and np.all(mc<extent+pad-1.,axis=1).any():break
                q=face-sign*d*B[2]
                if np.any(q<roi[0]-.15) or np.any(q>roi[1]+.15):break
                bundle[label].append(k);keys.append((j,sign,k));probes.append(q)
    if not probes:return rows,{"sampled_hidden_panels":0,"sampled_visibility_eyes":len(eyes)}
    q=np.vstack(probes);accepted=np.ones(len(q),bool)
    for eye in eyes:
        ids=np.flatnonzero(accepted)
        for start in range(0,len(ids),4096):
            sel=ids[start:start+4096];ray=q[sel]-eye;d=np.linalg.norm(ray,axis=1);dr=ray/np.maximum(d[:,None],1e-9)
            hit,_=packet_hits(tree,eye,dr,np.ones(len(d)),d-.7,np.ones(len(d),bool))
            accepted[sel]=np.isfinite(hit)&(d>2)
    oks=dict(zip(keys,np.all(accepted.reshape(-1,9),axis=1)));allowed={}
    for k,valid in bundle.items():
        for i in valid:
            if not oks[(*k,i)]:break
            allowed[k]=depths[i]
    out=[];count=0
    for j,r in enumerate(rows):
        plus,minus=allowed.get((j,1),0.),allowed.get((j,-1),0.)
        if max(plus,minus)>0:
            sign=1 if plus>=minus else -1;r={**r,"backing_allowance_cm":max(plus,minus),"backing_certificate":"sampled_occlusion_and_standing_clearance_not_solid_proof",
              "n":(np.array(r['n'])*sign).tolist(),"v":(np.array(r['v'])*sign).tolist()};count+=1
        out.append(r)
    return out,{"sampled_hidden_panels":count,"sampled_visibility_eyes":len(eyes),"sampled_standing_ground_points":len(feet),"tested_back_side_points":len(q),"limits":"A finite current-source visibility and body sample; unvisited jumps, sightlines and game collision remain unknown."}
