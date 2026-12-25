from io import BytesIO
from pathlib import Path
import os,struct,tempfile,unittest,zlib

import numpy as np
from PIL import Image
from pugc_toolkit.reflevel import read_level
from pugc_toolkit.scene import model,game_camera
from pugc_toolkit.visual_source_batches import add_batches
from pugc_toolkit.source_wvt import affine,bind_layers
from pugc_toolkit.rendering import renderer
from test_refvbsp import _fixture
from test_source_batches import parts


class WorldVertexPaint(unittest.TestCase):
    def test_actual_grid_vertex_stream_and_invalid_paint_do_not_change_shape(self):
        raw=bytearray(_fixture());ofs=struct.unpack_from('<I',raw,8+16*33)[0]
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'src.bsp'
            for i in range(25):struct.pack_into('<f',raw,ofs+20*i+16,(i/24)*255)
            p.write_bytes(raw);r=read_level(p,_surfaces=True)
            s=next(t['_level_surface'] for t in r['parts'] if t['_level_surface']['kind']=='displacement')
            self.assertTrue(np.allclose(s['displacement_paint_alpha'],np.arange(25)/24))
            struct.pack_into('<f',raw,ofs+16,float('nan'));p.write_bytes(raw)
            q=read_level(p,_surfaces=True)
            s=next(t['_level_surface'] for t in q['parts'] if t['_level_surface']['kind']=='displacement')
            self.assertNotIn('displacement_paint_alpha',s)
            for x,y in zip(r['parts'],q['parts']):self.assertEqual(x['faces'],y['faces']);self.assertEqual(x['vertices'],y['vertices'])

    def test_affine_and_explicit_incomplete_modes(self):
        self.assertEqual(affine('center .5 .5 scale 2 3 rotate 0 translate .1 .2'),[2,3,-.4,-.8])
        self.assertIsNone(affine('center 0 0 scale 1 1 rotate 28 translate 0 0'))
        pixel=np.array([[[23,203,143,255]]],np.uint8)
        def get(n,cut,size):return (pixel,'embedded','aaab',1,1,True) if n=='second' else None
        opts={'$basetexture2':'second','$blendmodulatetexture':'absent'}
        self.assertEqual(bind_layers(opts,get)[1]['source_blend_mode'],'vertex_only_missing_modulation_approximation')
        self.assertEqual(bind_layers({**opts,'$newlayerblending':'1'},get)[1]['source_blend_mode'],'vertex_only_nonstandard_shader_approximation')
        self.assertIsNone(bind_layers({'$basetexture2':'absent'},get))
        with self.assertRaises(ValueError):model(np.eye(3),[[0,1,2]],np.zeros((1,3,2)),source_blend_alpha=[[0,float('nan'),1]])

    def test_preview_pressure_prefers_available_source_pixels(self):
        from pugc_toolkit.visual_source_assets import _preview_extent
        cap=384<<20
        self.assertEqual(_preview_extent(1024,0,cap,4096,1024),1024)
        self.assertEqual(_preview_extent(1024,int(cap*.95),cap,4096,1024),128)
        self.assertIsNone(_preview_extent(1024,cap,cap,1,1))

    @unittest.skipUnless(os.environ.get('PUGC_TEST_CHROMIUM'),'real WebGL2')
    def test_world_transition_does_not_paint_pickable_geometry_inside_real_cutout(self):
        scenes=[]
        for painted in (False,True):
            scene,m,g,geo,uv=parts(); base=np.array([[[98,180,75,0],[160,110,86,255]]]*4,np.uint8)
            second=np.array([[[120,70,192,255]]],np.uint8);kw={}
            if painted:kw=dict(source_blend_url=m.image(second),source_uv_affine=[[1,1,0,0]]*3)
            m.register('fence',{},base,alpha_test=.4,**kw)
            groups={'fence':{-1:[(3,geo[0],uv,None,np.full((2,3),.8) if painted else None),(4,geo[1],uv,None,np.full((2,3),.8) if painted else None)]}}
            scene.blobs.update(m.blobs);add_batches(scene,groups,m,[],['left','right']);scene.manifest.update(mode='textured',bounds=scene.bounds(),project_sha256='0'*64);scenes.append(scene)
        size=(320,200);cam=game_camera([0,-400,65],[0,0,65],36,size)
        with tempfile.TemporaryDirectory() as d,renderer(*scenes,chromium=os.environ['PUGC_TEST_CHROMIUM']) as (engine,urls):
            out=[engine.capture(u,Path(d)/'fixture.png',resolution=size,camera=cam,preset='iso',ids=None,island=False,pick=True) for u in urls]
        ids=[np.frombuffer(zlib.decompress(q[2]),'u1').reshape(200,320,3)[:,:,0] for q in out]
        np.testing.assert_array_equal(*ids)
        for row in ids:
            central=row[100];self.assertGreater(np.sum(central==0),70);self.assertGreater(np.sum(central==3),20);self.assertGreater(np.sum(central==4),20)

    @unittest.skipUnless(os.environ.get('PUGC_TEST_CHROMIUM'),'real WebGL2')
    def test_real_webgl_endpoint_interior_modulation_and_cross_material_pixel_identity(self):
        scenes=[]
        for mode in ('red','blue','vertex','mask','control'):
            scene,m,g,geo,uv=parts();red=np.tile([230,15,12,255],(4,4,1)).astype('u1');blue=np.tile([13,18,230,255],(4,4,1)).astype('u1');mask=np.tile([1,192,0,255],(4,4,1)).astype('u1')
            blend=(mode in ('vertex','mask','control'));kw={}
            if blend:kw={'source_blend_url':m.image(blue),'source_uv_affine':[[1,1,0,0]]*3}
            if mode in ('mask','control'):kw['source_blend_mask_url']=m.image(mask)
            if mode=='control':kw['source_blend_force_zero']=True
            m.register('transition',{},blue if mode=='blue' else red,**kw)
            # Two adjacent quads, same material, with an independently picked ID on each side.
            # Weights increase from zero towards one continuously; same shared center edge.
            pairs=[]
            for j in range(2):
                w=(geo[j][:,:,0]+150)/300
                pairs.append((3+j,geo[j],uv,None,w if blend else None))
            scene.blobs.update(m.blobs);add_batches(scene,{'transition':{-1:pairs}},m,[],['left','right']);scene.manifest.update(mode='textured',bounds=scene.bounds(),project_sha256='0'*64);scenes.append(scene)
        size=(320,200);cam=game_camera([0,-400,65],[0,0,65],36,size)
        outputs=[]
        with tempfile.TemporaryDirectory() as d:
            for group in (scenes[:4],scenes[4:]):  # SceneStore intentionally retains at most four scenes
                with renderer(*group,chromium=os.environ['PUGC_TEST_CHROMIUM']) as (e,urls):
                    outputs.extend(e.capture(url,Path(d)/f'{j}.png',resolution=size,camera=cam,preset='iso',ids=None,island=False,pick=True) for j,url in enumerate(urls))
        ids=[np.frombuffer(zlib.decompress(o[2]),'u1').reshape(200,320,3)[:,:,0] for o in outputs]
        for idmap in ids[1:]:np.testing.assert_array_equal(ids[0],idmap)
        y=100;fg=ids[0][y]!=0;self.assertGreater(fg.sum(),180);xs=np.flatnonzero(fg)
        if ids[0][y,xs[0]]==4:xs=xs[::-1]  # orient the screen samples by the measured negative-X quad ID
        ims=[np.array(Image.open(BytesIO(o[0])).convert('RGB'),dtype=float)[y,xs] for o in outputs]
        r,b,v,mix,control=ims;np.testing.assert_array_equal(r,control);self.assertGreater(r[:,0].mean()-r[:,2].mean(),55);self.assertGreater(b[:,2].mean()-b[:,0].mean(),55)
        # We are looking at a wall only; projected canvas can crop both ends.
        self.assertLess(abs(v[5]-r[5]).sum(),abs(v[5]-b[5]).sum())
        self.assertLess(abs(v[-5]-b[-5]).sum(),abs(v[-5]-r[-5]).sum())
        center=len(xs)//2;self.assertTrue((v[center,[0,2]]>70).all(),v[center])
        self.assertLess(abs(mix[center]-r[center]).sum(),10)
        self.assertGreater(abs(mix[center]-v[center]).sum(),40)
