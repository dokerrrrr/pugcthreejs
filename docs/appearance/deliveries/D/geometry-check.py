#!/usr/bin/env python3
"""D-only independent geometric spot checks on archived native triangles (not game collision)."""
import argparse, json
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from shapely.geometry import MultiPoint
from shapely import contains_xy
from pugc_toolkit.game_space import TRANSFORM
from pugc_toolkit.mesh_library import MeshLibrary
from pugc_toolkit.placement_geometry import world_vertices, projected_heights
from pugc_toolkit.ugc_project import read_saved_pair

P=argparse.ArgumentParser()
P.add_argument('map',type=Path)
P.add_argument('meshes',type=Path)
P.add_argument('source_obj',type=Path)
a=P.parse_args()
raw,receipt,pair=read_saved_pair(a.map)
assert pair.get('pair_sha256')
parts={}
for line in a.source_obj.read_text().splitlines():
    if line.startswith('o '):
        name=line[2:];parts[name]=[]
    if line.startswith('v '):
        parts[name].append([float(x) for x in line.split()[1:]])
parts={n:np.array(v)+[51000,51000,1060] for n,v in parts.items()}
with MeshLibrary(a.meshes) as ml:
    T={}
    for obj, meta in zip(raw['objects'],receipt['instances'],strict=True):
        g=ml.geometry(obj['objectId'])
        T[meta['id']]=world_vertices(g,obj[TRANSFORM])[g.triangles]

def select(*prefix):
    return np.concatenate([t for n,t in T.items() if n.startswith(prefix)])

def finite(T,xy):
    y=projected_heights(T,xy)
    return y[np.isfinite(y)]

def top(T,xy):
    h=finite(T,xy)
    return float(h.max()) if len(h) else None

def ray_region(tris,xy,zlo,zhi):
    # Cull triangles by XY envelope; first two dimensions are projection axes.
    lo=tris[:,:,:2].min(1); hi=tris[:,:,:2].max(1)
    get=(lo<=xy).all(1)&(hi>=xy).all(1)
    h=finite(tris[get],xy)
    return h[(h>=zlo)&(h<=zhi)]

screen=select('warm_brick_screen')[:,:,[0,2,1]]
ret=select('warm_brick_return')[:,:,[1,2,0]]
openings={}
for name,t,center,near,far,nom in [
    ('screen-narrow',screen,50272.5,51530,51620,191),
    ('screen-wide',screen,50912.,51530,51620,226),
    ('open-return',ret,51095.5,49950,50033,137)]:
    # Find visually clear width along one horizontal slice. Verify a 2-D grid
    # through the central portion of each distinct opening, across full depth.
    scan=np.arange(center-165,center+166,1.)
    z=1190.
    clear=[len(ray_region(t,[x,z],near,far))==0 for x in scan]
    ix=int(np.argmin(np.abs(scan-center)))
    i=j=ix
    assert clear[ix], name
    while i and clear[i-1]: i-=1
    while j+1<len(scan) and clear[j+1]:j+=1
    lintel_scan = np.arange(1190.,1430.,.5)
    bottom = next(float(z) for z in lintel_scan if len(ray_region(t,[center,z],near,far)))
    rng=np.arange(1116.,bottom-3.,8.)
    probes=[[x,z] for x in np.linspace(scan[i]+5,scan[j]-5,11) for z in rng]
    blocked=sum(bool(len(ray_region(t,xy,near,far))) for xy in probes)
    assert blocked==0 and scan[j]-scan[i]+1>=nom-5,(name,blocked,scan[i],scan[j])
    openings[name]=dict(sampled_clear_width_cm=float(scan[j]-scan[i]+1),
        lintel_bottom_at_mid_cm=bottom, nominal_clear_width_cm=nom,
        clear_height_above_court_surface_at_mid_cm=round(bottom-1109,3),
        central_aperture_grid_rays=len(probes),blocked_samples=blocked)

root=np.array([51000.,51000.,1060.]); r=Rotation.from_euler('z',32,degrees=True)
ramp='diagonal_slit_transition_ramp'
rl=r.inv().apply(parts[ramp]-root)
lo=rl.min(0); hi=rl.max(0)
paths=[]
walk=select('courtyard_slate_paving','diagonal_slit_transition_ramp','raised_diagonal_slate_gallery')
for offset in [-65.,0.,65.]:
    y=(lo[1]+hi[1])/2+offset
    # Begin at the source ramp foot, then follow it 30 cm onto the raised deck.
    # The 65 cm paths are away from the walkway perimeter; not the wall routes.
    xvals=np.r_[np.linspace(lo[0],hi[0],41),hi[0]+np.arange(5,31,5)]
    heights=[]
    for x in xvals:
        w=r.apply([x,y,0])+root
        heights.append(top(walk,w[:2]))
    assert all(z is not None for z in heights)
    steps=np.diff(heights)
    assert min(steps)>-3.5 and max(steps)<6., (offset,steps)
    paths.append(dict(offset_cm=offset,start_height_cm=heights[0],end_height_cm=heights[-1],
        samples=len(heights),missing_samples=0,min_step_cm=float(min(steps)),max_step_cm=float(max(steps)),
        measured_rise_cm=heights[-1]-heights[0]))

roof='standing-seam_arcade_canopy'
canopy=select(roof)
skin=select(roof+'-skin')
fascia=select(roof+'-fascia')
q=MultiPoint(parts[roof][:,:2]).convex_hull.buffer(-16)
x0,y0,x1,y1=q.bounds
probes=np.array([[x,y] for y in np.arange(y0,y1,12) for x in np.arange(x0,x1,12) if contains_xy(q,x,y)])
roof_height=[top(canopy,p) for p in probes]
assert None not in roof_height
covered=sum(top(skin,p) is not None for p in probes)
px=r.inv().apply(parts[roof]-root)
rise=(px[:,2].max()-px[:,2].min()-29)/(px[:,1].max()-px[:,1].min())
error=[]
for p,z in zip(probes,roof_height):
    y=r.inv().apply([p[0]-root[0],p[1]-root[1],0])[1]
    ref=1060+px[:,2].min()+29+rise*(y-px[:,1].min())
    error.append(z-ref)
post_contacts=[]
gallery=select('raised_diagonal_slate_gallery')
for name in sorted(n for n in T if n.startswith('pale_arcade_post_')):
    t=T[name]; lo=t.min((0,1)); hi=t.max((0,1)); xy=(lo[:2]+hi[:2])/2
    deck=top(gallery,xy)
    can=finite(fascia,xy)
    assert deck is not None and len(can)>0, (name,deck,can)
    dh=float(lo[2]-deck); rh=float(min(can)-hi[2]);assert -3.<dh<1.5 and -7.<rh<1.5,(name,dh,rh)
    post_contacts.append(dict(id=name,base_minus_deck_cm=dh,fascia_underside_minus_post_top_cm=rh))

print(json.dumps(dict(scope='Sampled geometry from frozen map transforms and actual archived triangles only; no gameplay collision, shader or client validation',pair_sha256=pair['pair_sha256'],placements=len(T),opening_checks=openings,connector_paths=paths,roof=dict(interior_margin_cm=16,xy_pitch_cm=12,samples=len(probes),missing=0,skin_present=covered,roof_top_residual_to_reference_cm=[min(error),max(error)],source_crossfall_deg=float(np.degrees(np.arctan(rise))),contacts=post_contacts)),indent=2))
