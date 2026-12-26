import unittest, tempfile
from pathlib import Path
import numpy as np
from pugc_toolkit.sector_prop_identity import kind,origin_parts
from pugc_toolkit.sector_source_picker import elements
from pugc_toolkit.sector_pattern import metric,compare,structure

def region(split=1,hole=False):
    pieces=[];vs=[];idx={};faces=[]
    def panel(x,z,X,Z):
        vv=[(x,0,z),(X,0,z),(X,0,Z),(x,0,Z)];ix=[]
        for p in vv:
            if p not in idx:idx[p]=len(vs);vs.append(p)
            ix.append(idx[p])
        faces.extend([[ix[0],ix[1],ix[2]],[ix[0],ix[2],ix[3]]] if len(faces)%4==0 else [[ix[0],ix[1],ix[3]],[ix[1],ix[2],ix[3]]])
    if hole:
        # true 160 x 215 opening, no source triangle or floor standing in its place.
        for x,X in [(0,520),(680,1200)]:panel(x,0,X,215)
        for x,X in [(0,520),(520,680),(680,1200)]:panel(x,215,X,300)
    else:
        for x in range(split):
            for z in range(split):panel(x*1200/split,z*300/split,(x+1)*1200/split,(z+1)*300/split)
    part=dict(id='surface',name='wall',material='sandstone plaster',vertices_cm=vs,faces=faces,bounds_cm=[[0,0,0],[1200,0,300]])
    def row(i):return dict(id='tile'+str(i),kind='panel',owner='target',role='wall',source=['surface'],c=[150+300*i,0,150],u=[1.,0,0],v=[0.,0,1],n=[0.,-1,0],size=[300.,300.,0.],material=part['material'])
    return {'parts':[part]},dict(items=[row(i) for i in range(4)],roi_cm=[-50,-600,-35,1250,210,370]),{'walkable':[[[0,-390,0],[1200,-390,0],[1200,-140,0],[0,-140,0]]]}
class Economics(unittest.TestCase):
    def test_stable_picker_surface_id_independent_of_subdivisions(self):
        a,p,_=region(1);b,_,_=region(7);self.assertEqual(set(elements(a,{'surface'})[0]),set(elements(b,{'surface'})[0]))
    def test_unregistered_geometry_or_bounds_only_are_not_registered_props(self):
        ref,p,_=region();ref['parts'][0]['name']='sprp:1/mesh:0';rr={'id':'sprp:1','model':'woodencrate','geometry_status':'placement_only'};ref['level_evidence']={'format':'source1_vbsp21','static_props':[rr]};self.assertEqual(origin_parts(ref)[0]['surface'],('untyped_geometry',None))
        rr['geometry_status']='packed_render_mesh';self.assertEqual(origin_parts(ref)[0]['surface'],('placed_prop_render','sprp:1'))
        ref['level_evidence']['format']='other';self.assertEqual(origin_parts(ref)[0]['surface'],('untyped_geometry',None))
    def test_same_median_rotated_native_texture_fails_physical_directions(self):
        h=48;y,x=np.indices((h,h));a=np.zeros((h,h,3));a[:,:,0]=.38+.19*((x//5)%2);mask=np.ones((h,h),bool);axes=[[1,0,0],[0,1,0]];ref=metric(a,mask,[48.,48.],axes);row=dict(u=axes[0],v=axes[1]);mk=lambda a:{'_outer_lab':a,'_outer_known':mask,'image_pattern':structure(a,mask)}
        a0=compare({'source_metric':ref},mk(a),[48.,48.,0],row);q=compare({'source_metric':ref},mk(a.transpose(1,0,2)),[48.,48.,0],row)
        self.assertLess(a0[0],1e-5);self.assertGreater(q[1]['directional_loss'],.02);self.assertGreater(q[0],.015);self.assertTrue(q[1]['compared_lags_cm'])
        no=compare({'image_pattern':structure(a,mask)},mk(a.transpose(1,0,2)),[48.,48.,0],row);self.assertIsNone(no[1]['directional_loss']);self.assertEqual(no[1]['compared_lags_cm'],[])
    def test_same_colored_noise_not_a_flat_photo_swatch(self):
        y,x=np.indices((48,48));a=np.zeros((48,48,3));a[:,:,0]=.4;b=a.copy();b[:,:,0]+=.19*np.where((x+y)%2,1,-1);m=np.ones((48,48),bool)
        from pugc_toolkit.sector_pattern import local_axis
        self.assertLess(local_axis(structure(a,m),structure(a,m)),.00001);self.assertGreater(local_axis(structure(b,m),structure(a,m)),.001)

    def test_a_broad_missing_band_is_measured_separately_from_center_color(self):
        from pugc_toolkit.sector_prop_appearance import side_signature,distance
        q=np.zeros((48,48,3));q[:]=[.47,-.02,-.015];striped=q.copy();striped[15:27,:,0]=.86;mask=np.ones((48,48),bool);a=side_signature(q,mask);b=side_signature(striped,mask)
        self.assertEqual(a['median'],b['median']);delta,report=distance(a,b);self.assertGreater(report['different_broad_side_bands'],.25);self.assertGreater(delta,.3);self.assertLess(distance(a,a)[0],.0001)
