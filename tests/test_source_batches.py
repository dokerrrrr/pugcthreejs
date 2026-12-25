"""Analytic source transport controls; optional pixel-for-pixel Chromium test."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

import numpy as np
from pugc_toolkit.scene import new_scene, IDENTITY, model, game_camera
from pugc_toolkit.visual_materials import Materials
from pugc_toolkit.visual_source_batches import add_batches
from pugc_toolkit.rendering import renderer


def parts():
    def wall(left,right,y,top):
        vs=np.array([[left,y,0],[right,y,0],[right,y,top],[left,y,top]],float)
        return vs[[[0,1,2],[0,2,3]]]
    uv=np.array([[[0,0],[1,0],[1,1]],[[0,0],[1,1],[0,1]]],float)
    geometry=[wall(-150,0,0,140),wall(0,150,0,140),wall(-70,70,-14,95)]
    m=Materials(None)
    color=np.tile(np.array([192,152,63,255],np.uint8), (4,4,1))
    m.register('one',{},color)
    mask=color.copy();mask[:,:2,3]=0
    m.register('cut',{},mask,alpha_test=.49)
    groups={'one':{-1:[(3,geometry[0],uv,None),(4,geometry[1],uv,None)]},
            'cut':{-1:[(5,geometry[2],uv,None)]}}
    scene=new_scene('original','Original batch control');scene.blobs.update(m.blobs)
    return scene,m,groups,geometry,uv


class SourceBatches(unittest.TestCase):
    def test_chunk_boundaries_and_reserved_ids(self):
        s,m,g,_,_=parts()
        with patch('pugc_toolkit.visual_source_batches.CHUNK_TRIANGLES',3):
            out=add_batches(s,g,m,[],['left','right','cut'])
        self.assertEqual(out['displayed_triangles'],6);self.assertEqual(out['geometry_batches'],3)
        codes=[]
        for asset in s.models.values():
            n=len(asset.triangles)
            codes.extend(np.frombuffer(asset.data[-4*n:],'<u4').tolist())
            self.assertTrue(asset.asset['triangle_pick_codes'])
        self.assertEqual(sorted(codes),[3,3,4,4,5,5])
        tr=np.array([[0,1,2]],int);uv=np.zeros((1,3,2))
        for bad in ([2],[1<<24],[3.4],[-1],[3,4]):
            with self.assertRaises(ValueError):
                model(np.eye(3),tr,uv,triangle_pick_codes=bad)

    @unittest.skipUnless(os.environ.get('PUGC_TEST_CHROMIUM'),'set PUGC_TEST_CHROMIUM for the real pick pass')
    def test_batched_source_pick_pixels_equal_independent_meshes_including_alpha(self):
        bat,m,g,geo,uv=parts();order=['left','right','cut']
        add_batches(bat,g,m,[],order)
        old=new_scene('original','Individual control');old.blobs.update(m.blobs)
        for i,tri in enumerate(geo):
            v=tri[:,[0,2,1]][:,:,[0,2,1]].reshape(-1,3)/100;matid='one' if i<2 else 'cut'
            q=model(v,np.arange(6).reshape(2,3),uv[:,[0,2,1]],
                    [{'first_triangle':0,'triangle_count':2,'material':matid}])
            q.asset['materials']=[dict(m.rec[matid]['binding'],material=matid)]
            old.add(q,IDENTITY,id=order[i],objectId=i+1,assembly='control')
        for scene in (bat,old):scene.manifest.update(mode='textured',bounds=scene.bounds(),project_sha256='0'*64)
        size=(320,200);cam=game_camera([0,-400,65],[0,0,65],36,size)
        with TemporaryDirectory() as d,renderer(old,bat,chromium=os.environ['PUGC_TEST_CHROMIUM']) as (e,urls):
            outputs=[e.capture(url,Path(d)/f'{j}.png',resolution=size,camera=cam,preset='iso',ids=None,island=False,pick=True) for j,url in enumerate(urls)]
        a,b=[zlib.decompress(out[2]) for out in outputs]
        self.assertEqual(a,b)
        self.assertEqual(set(np.frombuffer(b,'u1').reshape(-1,3)[:,0]),{0,3,4,5})
