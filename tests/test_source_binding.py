"""Synthetic Source fixtures only: identity, bounded geometric registration and materials."""
import struct
import tempfile
import unittest
from pathlib import Path

from pugc_toolkit import refscene, refstudio, sector_survey
from pugc_toolkit.reflevel import read_level
from test_refvbsp import _fixture, _studio, NAME
from test_sector_survey import nav


def with_dirs(mdl, names):
    buf = bytearray(mdl)
    off = len(buf)
    buf.extend(bytes(4 * len(names)))
    for i, name in enumerate(names):
        struct.pack_into('<i', buf, off + 4*i, len(buf))
        buf.extend(name.encode() + b'\0')
    struct.pack_into('<2i', buf, 212, len(names), off)
    struct.pack_into('<i', buf, 76, len(buf))
    return bytes(buf)


class SourceBinding(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.base/'fixture.bsp'

    def test_displacement_small_unique_drift_changes_no_vertices_or_grid(self):
        raw = bytearray(_fixture())
        pos = struct.unpack_from('<I', raw, 8+16*26)[0]
        # Scale the 4 HU quad to 400 HU: second nearest corner is unambiguous.
        vpos = struct.unpack_from('<I', raw, 8+16*3)[0]
        for j in range(4):
            xyz = struct.unpack_from('<3f', raw, vpos+j*12)
            struct.pack_into('<3f', raw, vpos+j*12, *(x*100 for x in xyz))
        exact = read_level(self.path, _raw=raw)
        struct.pack_into('<3f', raw, pos, .61, .3, 0)
        drift = read_level(self.path, _raw=raw)
        self.assertEqual(drift['parts'], exact['parts'])
        e = drift['level_evidence']['displacement_start_registration']
        self.assertEqual(e['extended_tolerance_count'], 1)
        self.assertEqual(e['examples'][0]['face_index'], 0)
        self.assertGreater(e['examples'][0]['runner_up_hu'], 399.)
        struct.pack_into('<3f', raw, pos, 1.01, 0, 0)
        with self.assertRaisesRegex(ValueError, 'start.*corner'):read_level(self.path, _raw=raw)
        # Between two close corners: closest is within the expanded tolerance but ambiguous.
        small = bytearray(_fixture())
        vpos = struct.unpack_from('<I', small, 8+16*3)[0]
        struct.pack_into('<3f', small, vpos+12, 0, 1.4, 0)
        struct.pack_into('<3f', small, pos, 0, .7, 0)
        with self.assertRaisesRegex(ValueError, 'start.*corner'):read_level(self.path, _raw=small)

    def test_stale_nav_only_exact_named_member_can_override_size(self):
        ours = nav(123)
        self.path.write_bytes(_fixture(pak_extra=[('maps/fixture.nav', ours), ('maps/foreign.nav',nav(124))]))
        ref=refscene.build(self.path, split=False)
        _, prov=sector_survey._nav_game(ref, sector_survey.parse_nav16(ours))
        self.assertEqual(prov['source_size_status'],'stale_size_exact_embedded_nav')
        self.assertEqual(prov['embedded_nav_member'], 'maps/fixture.nav')
        with self.assertRaisesRegex(ValueError, 'does not match'):
            sector_survey._nav_game(ref, sector_survey.parse_nav16(nav(124)))
        # Even a foreign NAV with a forged matching size cannot override known bytes.
        with self.assertRaisesRegex(ValueError,'does not match'):
            sector_survey._nav_game(ref,sector_survey.parse_nav16(nav(self.path.stat().st_size)))
        self.path.write_bytes(_fixture(pak_extra=[('maps/other.nav',ours)]))
        with self.assertRaisesRegex(ValueError, 'does not match'):
            sector_survey._nav_game(refscene.build(self.path),sector_survey.parse_nav16(ours))
        self.path.write_bytes(_fixture(pak_extra=[('maps/Fixture.nav',ours),('maps/fixture.nav',ours)]))
        with self.assertRaisesRegex(ValueError, 'does not match'):
            sector_survey._nav_game(refscene.build(self.path),sector_survey.parse_nav16(ours))

    def test_compiled_directories_in_order_with_evidence_not_basename_search(self):
        mdl,vvd,vtx=_studio()
        mdl=with_dirs(mdl,['models\\wrong\\','models\\second\\'])
        _,p=refstudio.render_parts(mdl,vvd,vtx,with_uv=True)
        self.assertEqual(p[0]['material_candidates'],['models/wrong/clay01','models/second/clay01'])
        self.path.write_bytes(_fixture(assets={NAME:(mdl,vvd,vtx)},pak_extra=[
            ('materials/models/second/clay01.vmt',b'fixture'),('materials/clay01.vmt',b'wrong')]))
        studio=read_level(self.path,_surfaces=True,packed_models=[NAME])['parts'][-1]
        self.assertEqual(studio['material'],'models/second/clay01')
        self.assertEqual(studio['_level_surface']['studio_material_label'],'clay01')
        # Malformed directory table is not silently interpreted as a valid binding.
        bad=bytearray(mdl);struct.pack_into('<i',bad,216,len(mdl)+4)
        with self.assertRaises(ValueError):refstudio.render_parts(bad,vvd,vtx)

    def test_embedded_material_bytes_do_not_require_an_external_root(self):
        try:from srctools.vtf import VTF
        except ImportError:self.skipTest('optional srctools')
        from pugc_toolkit.visual_source_assets import SourceLibrary
        vmt=b'LightmappedGeneric { "$basetexture" "brick/a" }'
        self.path.write_bytes(_fixture(pak_extra=[('Materials/Brick/A.VMT',vmt),('materials/brick/a.vtf',b'pixel')]))
        lib=SourceLibrary(self.path,())
        try:
            self.assertEqual(lib.read('brick/a.vmt',len(vmt)),(vmt,'embedded_source_bsp_pak'))
            self.assertEqual(lib.read('brick/a.vtf',4),None)
            self.assertEqual(lib.material('brick/a')[1]['$basetexture'],'brick/a')
        finally:lib.close()

    def test_signed_scope_preserves_entire_displaced_face_not_just_base_quad(self):
        self.path.write_bytes(_fixture())
        complete=refscene.build(self.path,units_cm=1,split=False)
        def scope(box):
            return refscene.build(self.path,units_cm=1,split=False,packed_roi=box,packed_roi_context_cm=0.,
                                  _surface_hook=lambda *a:None,_visual_scope_cm=box)
        # Original terrain bulges up to z=3 despite its flat z=0 base.
        use=scope([3.9,1.9,2.9,4.1,2.1,3.1])
        self.assertEqual(complete['parts'][0]['vertices_cm'],use['parts'][0]['vertices_cm'])
        self.assertEqual(complete['parts'][0]['faces'],use['parts'][0]['faces'])
        local=scope([0,0,-1,1,1,1])
        ev=local['level_evidence']['visual_world_scope']
        self.assertEqual(ev['whole_parts_outside_halo'],1)
        self.assertEqual(ev['triangles_outside_halo'],2)
        self.assertEqual(ev['retained_world']['triangles'],32)
        self.assertEqual(complete['parts'][0]['vertices_cm'],local['parts'][0]['vertices_cm'])
        frame=refscene.source1_frame(self.path,units_cm=1,split=False)
        self.assertEqual(frame['alignment'],complete['alignment'])
        self.assertEqual(frame['source']['sha256'],complete['source']['sha256'])

    def test_legacy_static_mdl_root_lod_with_no_animation_interpretation(self):
        mdl,vvd,vtx=_studio()
        reference=refstudio.render_parts(mdl,vvd,vtx)
        # One group/strip, independent offsets to all index/vertex tables:
        # the post-48 tessellation words are padding for older fixtures.
        for ver in (44,45,46,47,48):
            buf=bytearray(mdl);struct.pack_into('<I',buf,4,ver)
            ev,parts=refstudio.render_parts(buf,vvd,vtx)
            self.assertEqual(parts,reference[1]);self.assertEqual(ev['mdl_version'],ver)
            struct.pack_into('<I',buf,152,0)
            with self.assertRaisesRegex(ValueError,'static MDL'):refstudio.render_parts(buf,vvd,vtx)

    def test_missing_model_exactly_mounted_from_explicit_root_not_claimed_as_packed(self):
        from pugc_toolkit.refvbsp import _Bsp,_pak_index
        from pugc_toolkit.refstudio_assets import MountedModels
        import io
        root=self.base/'local'; mroot=root/'models'; mroot.mkdir(parents=True)
        from test_refvbsp import OUTSIDE
        mdl,vvd,vtx=_studio();key=OUTSIDE.lower();stem=key[:-4]
        for k,r in [(key,mdl),(stem+'.vvd',vvd),(stem+'.dx90.vtx',vtx)]:
            target=root/k;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(r)
        self.path.write_bytes(_fixture())
        kw=dict(units_cm=1,split=False,packed_roi=[-100]*3+[100]*3,packed_roi_context_cm=0,
                _visual_scope_cm=[-200]*3+[200]*3,_surface_hook=lambda *a:None)
        plain=refscene.build(self.path,**kw); extra=refscene.build(self.path,**kw,_local_model_roots=[root])
        self.assertEqual(plain['level_evidence']['static_props'][1]['geometry_status'],'placement_only')
        ev=extra['level_evidence']; prop=ev['static_props'][1]
        self.assertEqual(prop['geometry_status'],'supplied_mesh')
        self.assertEqual(set(prop['bounds_evidence']['studio_component_origins'].values()),{'user_selected_local_model_files'})
        self.assertNotIn('embedded_companions',prop);self.assertEqual(ev['pak_model_directory']['mdl_entries'],1)
        self.assertEqual(ev['explicit_source_model_library']['indexed_external_components'],3)
        self.assertEqual(ev['explicit_source_model_library']['local_mesh_bytes'],sum(map(len,(mdl,vvd,vtx))))
        # Explicit root cannot escape through a symlink or an untrusted model path.
        forbidden=self.base/'forbidden.mdl';forbidden.write_bytes(mdl)
        (mroot/'linked.mdl').symlink_to(forbidden)
        mount=MountedModels(None,{},[{'model':'models/linked.mdl'},{'model':'models/../forbidden.mdl'}],[root])
        self.assertEqual(mount.index,{})

    def test_camera_chirality_is_source_faithful_only_with_explicit_mirror(self):
        import numpy as np
        from pugc_toolkit.scene import game_camera
        # At Source yaw=0, right = -Y. A test point just to camera-right
        # must project to increasing pixel x, regardless of a texture's lettering.
        for mirror,sign in ((False,-1),(True,1)):
            orig,dst,mat=refscene._alignment_frame(1,'Z',[0]*3,[0]*3,0,mirror)
            p=(np.array([[0,0,50],[200,0,50],[200,-20,50]])-orig)@mat.T+dst
            cam=game_camera(p[0],p[1],60,(200,140));world=np.asarray(cam['matrix'])
            delta=(p[2]-p[1])[[0,2,1]]/100
            self.assertGreater(sign * (delta @ world[:3,0]),.1)

    def test_real_opaque_leaf_not_dropped_and_windows_paths_are_literal(self):
        try: from srctools.vtf import VTF, ImageFormats
        except ImportError:self.skipTest('optional srctools')
        from io import BytesIO
        from pugc_toolkit.visual_source_assets import SourceLibrary
        from pugc_toolkit.visual_scene import confirmed_appearance_surface
        v=VTF(8,8,thumb_fmt=ImageFormats.NONE);v.get().copy_from(bytes([23,40,18,255])*64)
        buf=BytesIO();v.save(buf)
        vmt=br'VertexLitGeneric { "$basetexture" "models\foliage\texture" }'
        self.path.write_bytes(_fixture(pak_extra=[('materials/models/foliage/leaves.vmt',vmt),
            ('materials/models/foliage/another.vmt',vmt),('materials/models/foliage/texture.vtf',buf.getvalue())]))
        lib=SourceLibrary(self.path,[])
        try:
            im,info,cut=lib.resolve('models/foliage/leaves')
            self.assertEqual(info['source_texture_label'],'models/foliage/texture')
            self.assertTrue(confirmed_appearance_surface(dict(info,binding={'alpha_test':cut})))
            self.assertFalse(confirmed_appearance_surface(dict(appearance='unknown_appearance',binding={'alpha_test':0})))
            other,_,_=lib.resolve('models/foliage/another');self.assertIs(other,im)
            report=lib.report();self.assertEqual(report['read_bytes'],len(buf.getvalue())+2*len(vmt))
            self.assertEqual(report['retained_preview_bytes'],8*8*4)
        finally:lib.close()
