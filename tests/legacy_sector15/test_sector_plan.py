"""Reusable multi-format two-room geometry. All assets are original and generated in this test."""
import base64
import json
import struct
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from pugc_toolkit import refscene

# The two independent six-face slabs have the same shape in all four containers.
FACE=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
def panels():
    return [[(offset+x,y,z) for z in (-40,0) for x,y in [(0,0),(450,0),(450,420),(0,420)]] for offset in (0,2100)]
def faces_flat(): return [tuple(8*i+j for j in f) for i,_ in enumerate(panels()) for f in FACE]
def vec(v):return '('+' '.join(map(str,v))+')'
def obj():
    xyz=[v for part in panels() for v in part]
    return ('g sheets\nusemtl stone\n'+''.join('v %s %s %s\n'%v for v in xyz)
           +''.join('f '+' '.join(str(j+1) for j in f)+'\n' for f in faces_flat())).encode()
def vmf():
    chunks=[]
    for part in panels():
        sides=[]
        for j,f in enumerate(FACE):
            # Valve brush planes list 3 points clockwise as seen from the outside.
            plane=' '.join(vec(part[k]) for k in reversed(f[:3]))
            sides.append(f'side {{ "id" "{j}" "material" "stone" "plane" "{plane}" }}')
        chunks.append("solid {\n"+"\n".join(sides)+"\n}")
    return ('world { "classname" "worldspawn"\n'+'\n'.join(chunks)+'\n}').encode()
def bsp():
    vs=[v for a in panels() for v in a];faces=faces_flat();ident=struct.pack('<i',29)
    def rows(fmt,things):return b''.join(struct.pack('<'+fmt,*a) for a in things)
    verts=rows('3f',vs);edges=[(0,0)];indices=[];faces_raw=[];planes=[]
    import numpy as np
    for j,f in enumerate(faces):
        p,q,r=[np.array(vs[k]) for k in f[:3]];a=np.cross(q-p,r-p);a=a/np.linalg.norm(a)
        planes.append((*a,float(a@p),int(abs(a).argmax())));start=len(indices)
        for h,k in zip(f,f[1:]+f[:1]):edges.append((h,k));indices.append((len(edges)-1,))
        faces_raw.append((j,0,start,4,0,255,255,255,255,-1))
    data={1:rows('4fi',planes),2:struct.pack('<ii16s6I',1,8,b'stone',16,16,0,0,0,0),3:verts,
        6:rows('8fii',[(1,0,0,0,0,1,0,0,0,0)]),7:rows('Hhihh4Bi',faces_raw),12:rows('HH',edges),
        13:rows('i',indices),14:rows('9f7i',[(0,)*15+(len(faces),)])}
    pos=4+15*8;table=[];body=b''
    for k in range(15):
        b=data.get(k,b'');table.append((pos+len(body),len(b)));body+=b
    return ident+rows('ii',table)+body
def gltf():
    xyz=[v for p in panels() for v in p]
    blob=b''.join(struct.pack('<3f',*v) for v in xyz)
    ix=[k for f in faces_flat() for k in (f[0],f[1],f[2],f[0],f[2],f[3])]
    ind=struct.pack('<'+'H'*len(ix),*ix);buf=blob+ind
    d={'asset':{'version':'2.0'},'scene':0,'scenes':[{'nodes':[0]}],'nodes':[{'mesh':0}],
     'meshes':[{'name':'sheets','primitives':[{'attributes':{'POSITION':0},'indices':1,'material':0}]}],
     'materials':[{'name':'stone'}],'buffers':[{'uri':'data:application/octet-stream;base64,'+base64.b64encode(buf).decode(),'byteLength':len(buf)}],
     'bufferViews':[{'buffer':0,'byteLength':len(blob),'target':34962},{'buffer':0,'byteOffset':len(blob),'byteLength':len(ind),'target':34963}],
     'accessors':[{'bufferView':0,'componentType':5126,'type':'VEC3','count':len(xyz),'min':[0,0,-40],'max':[2550,420,0]},
                  {'bufferView':1,'componentType':5123,'type':'SCALAR','count':len(ix)}]}
    return json.dumps(d).encode()


@unittest.skipUnless(find_spec('shapely') and find_spec('numpy') and find_spec('scipy'),'sector optional geometry stack not installed')
class SectorPlanIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.t=Path(self.tmp.name)
        self.walk=[[[i+12,10,0],[i+430,10,0],[i+430,410,0],[i+12,410,0]] for i in (0,2100)]
        self.s={'walkable':self.walk,'roi_cm':[-100,-100,-144,600,640,360],'landmarks':[]}
    def runplan(self,ext,b,**survey):
        from pugc_toolkit.sector_plan import plan
        path=self.t/('two.'+ext);path.write_bytes(b)
        r=refscene.build(path,units_cm=1,up_axis='Z',split=False)
        return plan(r,dict(self.s,**survey),budget=30,reserve=3)
    def test_four_real_containers_agree_on_geometry_global_budget_and_both_crops(self):
        for ext,raw in [('obj',obj),('vmf',vmf),('bsp',bsp),('gltf',gltf)]:
            with self.subTest(ext=ext):
                a=self.runplan(ext,raw());b=self.runplan(ext,raw(),roi_cm=[1950,-100,-144,2660,640,360])
                self.assertEqual(a['global_selection_sha256'],b['global_selection_sha256'])
                self.assertEqual(a['cell_allocation'], b['cell_allocation'])
                self.assertEqual(a['sector_cap']+a['map_allocation']['rest']+a['unspent_reserve']+a['unused_unallocated'],30)
                self.assertEqual(a['sector_cap'],b['sector_cap'])
                self.assertTrue(set(r['id'] for r in a['items']).isdisjoint(r['id'] for r in b['items']))
                floors=[r for r in a['items'] if r['role']=='floor' and r.get('support')]
                self.assertTrue(floors);self.assertTrue(any(abs(r['c'][2])<3 and r['size'][0]*r['size'][1]>=140000 for r in floors))
    def test_cropped_source_and_empty_survey_are_not_a_budget(self):
        with self.assertRaisesRegex(ValueError,'rest of the map|whole-map budget|crop or its complement'):
            self.runplan('obj',obj(),roi_cm=[-100,-100,-144,3000,640,360])
        with self.assertRaisesRegex(ValueError,'whole-map'):
            self.runplan('obj',obj(),walkable=[])
    def test_floor_bridge_never_closes_a_real_hole(self):
        from shapely import box, union_all
        from pugc_toolkit.sector_support import compact_rects
        pad=box(0,0,540,440); hole=box(210,145,330,295)
        source=pad.difference(hole);needed=source.intersection(box(6,6,535,435))
        panels=union_all([box(*r) for r in compact_rects(needed,source)])
        self.assertLess(panels.intersection(hole.buffer(-4)).area,0.1)
        self.assertGreater(panels.intersection(needed).area/needed.area,.94)
        # Equivalent split on solid ground may be compacted into one supported rectangle.
        two=union_all((box(0,0,240,440),box(270,0,540,440)))
        self.assertEqual(len(compact_rects(two,pad)),1)
    def test_open_or_duplicate_five_faces_are_not_closed_stock_boxes(self):
        from pugc_toolkit.sector_surface import box_like
        verts=[(x,y,z) for z in (0,100) for x,y in [(0,0),(100,0),(100,100),(0,100)]]
        def part(faces):
            tris=[]
            for a,b,c,d in faces:tris.extend(([a,b,c],[a,c,d]))
            return {"obb":{"center_cm":[50,50,50],"size_cm":[100,100,100],"yaw_deg":0},
                    "vertices_cm":verts,"faces":tris}
        self.assertTrue(box_like(part(FACE)))
        self.assertFalse(box_like(part(FACE[:-1]+FACE[:1])))
    def test_repairs_are_measured_bounded_and_budget_neutral(self):
        from pugc_toolkit.sector_edit import reviewed
        plan=self.runplan('obj',obj()); key=plan['items'][0]['id']
        add=dict(id='m-deck',kind='panel',role='floor',center_cm=[200,210,0],size_cm=[60,80,0],
                 source=['r00001'],evidence='additional authorized source section, survey corner (example)')
        rows,notes=reviewed(plan,{'items':{key:{'omit':True,'reason':'duplicate overlapping surface'}}, 'add':[add]})
        self.assertEqual(len(rows),plan['sector_cap']);self.assertEqual(rows[-1]['id'],'m-deck');self.assertEqual(len(notes),2)
        with self.assertRaisesRegex(ValueError,'exceed'):reviewed(plan,{'add':[add]})
        with self.assertRaisesRegex(ValueError,'outside'):reviewed(plan,{'items':{key:{'replace':{**add,'center_cm':[90000,0,0]}}}})
        with self.assertRaisesRegex(ValueError,'evidence'):reviewed(plan,{'items':{key:{'replace':{'size_cm':[50,50,1]}}}})
        with self.assertRaisesRegex(ValueError,'dimensions'):reviewed(plan,{'items':{key:{'replace':{**add,'size_cm':[-80,80,4]}}}})
    def test_mandatory_landmark_needs_positive_shape_evidence(self):
        with self.assertRaisesRegex(ValueError,'evidence'):
            self.runplan('obj',obj(),landmarks=[{'id':'crate', 'center_cm':[210,200,70],'size_cm':[85,70,140],'force':True}])
    def test_rational_scenery_does_not_turn_a_perforated_object_into_an_occluder(self):
        import numpy as np
        from pugc_toolkit.sector_plan import Walk,_visibility
        w=Walk({'walkable':[[[0,0,0],[10,0,0],[10,10,0],[0,10,0]]]})
        def panel(x,m):
            return dict(kind='panel',material=m,u=[0,1,0],v=[0,0,1],n=[1,0,0],c=[x,0,150],size=[400,400,0])
        visible,_=_visibility([panel(70,'opaque'),panel(160,'opaque')],w)
        through,_=_visibility([panel(70,'fence'),panel(160,'opaque')],w)
        self.assertEqual(visible[1],0);self.assertGreater(through[1],0)
