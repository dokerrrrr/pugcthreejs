"""Minimum cardinality overlapping rectangle cover of a measured rectilinear
plane domain. Geometry alone, never map IDs. Irregular inputs may use a clearly
reported *contained grid subset*, not an assertion of continuous optimum.
"""
from __future__ import annotations
import numpy as np
from shapely import box,covers
from scipy.sparse import csr_matrix
from scipy.optimize import Bounds, LinearConstraint, milp
from shapely.affinity import affine_transform

def _grid(poly):
    rings=[np.asarray(r.coords) for r in (poly.exterior,*poly.interiors)]
    all_=np.vstack(rings);e=np.vstack([np.diff(a,axis=0) for a in rings])
    orth=bool(np.all(np.min(abs(e),axis=1)<.10));bounds=poly.bounds
    def cuts(axis):
        full=sorted(set(np.round(all_[:,axis],3)));keep=[]
        for v in full:
            if not keep or v-keep[-1]>.10:keep.append(v)
        if len(keep)<=25 and orth:return np.asarray(keep)
        # Missing area is explicit: only cells *entirely* in the polygon qualify.
        a,b=bounds[axis],bounds[axis+2];regular=np.linspace(a,b,14)
        focused=full if len(full)<=13 else [full[k] for k in np.linspace(0,len(full)-1,13,dtype=int)]
        return np.unique(np.r_[regular,focused])
    return cuts(0),cuts(1),orth

def _maximal(mask):
    ny,nx=mask.shape;rs=[]
    for y0 in range(ny):
        live=np.ones(nx,bool)
        for y1 in range(y0,ny):
            live&=mask[y1]
            if not live.any():break
            trans=np.diff(np.r_[0,live.astype(int),0])
            for x0,x1 in zip(np.flatnonzero(trans==1),np.flatnonzero(trans==-1)):
                if y0>0 and mask[y0-1,x0:x1].all() or y1+1<ny and mask[y1+1,x0:x1].all():continue
                rs.append((x0,y0,x1,y1+1))
    return rs

def _fit(p,min_width,min_area):
    x,y,orth=_grid(p)
    if len(x)<2 or len(y)<2:return None
    xl,yl=np.meshgrid(x[:-1],y[:-1]);xr,yr=np.meshgrid(x[1:],y[1:]);safe=p.buffer(.105,join_style='mitre')
    mask=covers(safe,box(xl,yl,xr,yr));cell=(xr-xl)*(yr-yl);refmask=np.flatnonzero(mask)
    if not len(refmask):return None
    rs=[r for r in _maximal(mask) if min(x[r[2]]-x[r[0]],y[r[3]]-y[r[1]])>=min_width and (x[r[2]]-x[r[0]])*(y[r[3]]-y[r[1]])>=min_area]
    if not rs or len(rs)>420:return None
    shapes=[];areas=[];eligible=np.zeros(mask.shape,bool)
    for l,b,R,T in rs:
        temp=np.zeros(mask.shape,bool);temp[b:T,l:R]=True;eligible|=temp
        shapes.append(temp.ravel());areas.append(cell[temp].sum())
    idx=np.flatnonzero(eligible);H=csr_matrix(np.array(shapes,dtype=float)[:,idx].T);total=float(cell.ravel()[idx].sum())
    # Secondary overlap cost cannot cost a primary object: its total is <0.1.
    c=1.+np.array(areas)/(max(1.,total)*len(rs)*12)
    if len(rs)==1:chosen=[0];proven=True
    else:
        # A deterministic node budget avoids changing the author's map merely
        # because another process happened to delay a wall-clock-limited solve.
        op=milp(c,integrality=np.ones(len(rs),int),bounds=Bounds(0.,1.),constraints=LinearConstraint(H,1.,np.inf),
             options={"node_limit":96,"mip_rel_gap":0.,"presolve":True})
        if op.x is None:return None
        chosen=np.flatnonzero(op.x>.5);proven=op.status==0
        if not np.all(np.asarray(H[:,chosen].sum(1)).ravel()>=1):return None
    actual=[(float(x[rs[k][0]]),float(y[rs[k][1]]),float(x[rs[k][2]]),float(y[rs[k][3]])) for k in chosen]
    if not all(safe.covers(box(*r)) for r in actual):return None
    return actual,{'solved_grid_cells':len(idx),'maximal_rectangles':len(rs),'minimum_for_eligible_grid_proven':bool(proven),'rectilinear':orth,'measured_domain_area_cm2':float(p.area),'covered_domain_area_cm2':total,'panel_count':len(actual),'overlap_area_cm2':float(sum(areas[k] for k in chosen)-total)}

def cover(poly,*,min_width=12.,min_area=500.):
    if poly.area<min_area:return None
    e=np.diff(np.asarray(poly.minimum_rotated_rectangle.exterior.coords),axis=0);q=e[np.argmax((e*e).sum(1))]
    a=np.arctan2(q[1],q[0])%(np.pi/2);angles=[0.] if min(a,np.pi/2-a)<.01 else [a,0.]
    # A plus-shaped footprint can have a diagonal minimum-area envelope;
    # the real orthogonal edges, not this envelope, determine its natural axes.
    xy=np.asarray(poly.exterior.coords);segments=np.diff(xy,axis=0)
    major=np.argsort(-np.linalg.norm(segments,axis=1))
    for j in major[:16]:
        e=segments[j];ang=float(np.arctan2(e[1],e[0])%(np.pi/2))
        if all(min(abs(ang-b),np.pi/2-abs(ang-b))>.008 for b in angles):angles.append(ang)
        if len(angles)>=4:break
    result=None
    for t in angles:
        c,s=float(np.cos(t)),float(np.sin(t));p=affine_transform(poly,[c,s,-s,c,0,0]);ans=_fit(p,min_width,min_area)
        if ans is None:continue
        r,info=ans
        # Don't compare minimum counts until physical coverage is comparable.
        score=(round(info['covered_domain_area_cm2']/poly.area,3),-len(r),-info['overlap_area_cm2'])
        if result is None or score>result[0]:result=(score,c,s,r,info)
    return result[1:] if result else None

def layout(spec):
    from shapely import Polygon,union_all
    if not isinstance(spec,dict) or spec.get('schema')!='pugc.surface-outline/1':raise ValueError("Expected a pugc.surface-outline/1 measured plane-cm outline, not an image.")
    if set(spec)-{'schema','outer','holes','min_side_cm','min_area_cm2'}:raise ValueError("Unknown surface outline fields.")
    holes=spec.get('holes',[])
    if not isinstance(holes,list) or len(holes)>64:raise ValueError("Maximum 64 explicit openings.")
    def ring(x):
        try:q=np.asarray(x,float)
        except (ValueError,TypeError):raise ValueError("A ring needs measured finite UV pairs.")
        if q.ndim!=2 or q.shape[1]!=2 or not 3<=len(q)<=3000 or not np.isfinite(q).all() or np.max(abs(q))>1e7:raise ValueError("A ring needs 3..3000 bounded finite UV pairs in centimetres.")
        return q
    rings=[ring(spec.get('outer')),*(ring(h) for h in holes)]
    if sum(map(len,rings))>4500:raise ValueError("At most 4500 outline vertices; simplify the measured outline without deleting openings.")
    p=Polygon(rings[0],rings[1:])
    if not p.is_valid or not 1<=p.area<=1e11:raise ValueError("Invalid outline; holes must be genuine interiors of a simple measured boundary.")
    side=spec.get('min_side_cm',12.);size=spec.get('min_area_cm2',500.)
    if type(side) not in (float,int) or type(size) not in (float,int) or not 0<side<=1e4 or not 0<size<=1e8:raise ValueError("Invalid minimum panel size.")
    answer=cover(p,min_width=side,min_area=size)
    if answer is None:raise ValueError("No safely inscribed panel layout at this tolerance/size.")
    c,s,rs,report=answer;fits=[affine_transform(box(*r),[c,-s,s,c,0.,0.]) for r in rs];merged=union_all(fits)
    if merged.difference(p.buffer(.11,join_style='mitre')).area>.01:raise AssertionError("A rectangle crosses the measured opening.")
    return {'schema':'pugc.surface-cover/1','space':'measured plane UV centimetres','explicit_openings':len(holes),
      'panels':[{'center_uv_cm':list(f.centroid.coords[0]),'size_cm':[float(X-x),float(Y-y)],'u':[c,s],'v':[-s,c],
                 'corners_uv_cm':list(map(list,f.exterior.coords[:-1]))} for f,(x,y,X,Y) in zip(fits,rs)],
      'coverage':{**report,'actual_union_area_cm2':float(merged.area),'missing_measured_area_cm2':float(p.difference(merged).area),'unmeasured_area_cm2_numeric':float(merged.difference(p).area)},
      'meaning':'Minimum count applies only to eligible grid cells in the selected orientation when certified optimal; another arbitrary orientation or native shape may differ. All rectangles must still fit actual stock and be checked in the saved map.'}
