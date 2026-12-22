from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image

from pugc_toolkit.appearance_views import (
    Camera, Material, Scene, Texture, TriangleBatch, compare_scenes,
)
from pugc_toolkit.appearance_views_input import to_cameras
from pugc_toolkit.appearance_views_render import (
    ALPHA_UNKNOWN, BLENDED, COINCIDENT, COLOR_UNKNOWN, SUPPORTED, raster,
)
from pugc_toolkit.camera_motion import camera_record


def quad(z=0, extent=50):
    vertices = np.array([[-extent,-extent,z],[extent,-extent,z],[extent,extent,z],[-extent,extent,z]])
    faces = [[0,1,2],[0,2,3]]
    uv = np.array([[0,1],[1,1],[1,0],[0,0]])
    return vertices[faces], uv[faces]


def striped(rotate=False, half_period=8):
    row = np.where((np.arange(64)//half_period)%2,240,30).astype(np.uint8)
    img = np.empty((64,64,4),np.uint8)
    img[:,:,:3] = row[None,:,None]
    img[:,:,3] = 255
    if rotate:
        img = np.rot90(img).copy()
    return img


def scene(tex, *, z=0, extent=50, label="stripe", repeat=1):
    p,uv = quad(z,extent)
    mat = Material(label,"textured",texture=Texture(tex,"clamp","clamp"))
    return Scene((TriangleBatch(p,mat,uv*repeat,region="upper panel"),), {"fixture":label})


CAM = Camera("plan",(0,0,1),(0,1,0),(0,0,0),128.)
OBLIQUE = Camera("diagonal",(.36,-.39,1),(0,0,1),(0,0,0),173.)


class AppearanceViewTests(unittest.TestCase):
    def test_same_texture_true_frames_and_spatial_negative_controls(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        src = scene(striped())
        out = tmp_path / "exact"
        exact = compare_scenes(src,src,cameras=(CAM,OBLIQUE),out_dir=out,width=128,height=106)
        rotated = compare_scenes(src,scene(striped(True)),cameras=(CAM,OBLIQUE),width=128,height=106)
        different = compare_scenes(src,scene(striped(half_period=4)),cameras=(CAM,OBLIQUE),width=128,height=106)
        assert exact["summary"]["fully_framed_views"] == 2
        assert exact["summary"]["overall_similarity_score"] is None
        assert json.loads(json.dumps(exact)) == json.loads((out/"report.json").read_text())
        for cam in (CAM,OBLIQUE):
            a, b, c = (r["views"][cam.name] for r in (exact,rotated,different))
            assert all(x["geometry_only"]["projected_mesh_silhouette_iou"] == 1 for x in (a,b,c))
            assert all(x["base_color_support"]["fraction_of_front_candidate_union"] == 1 for x in (a,b,c))
            assert a["color"]["mean_oklab_distance"] == 0
            assert a["color"]["p90_oklab_distance"] == 0
            assert abs(a["whole_frame_pattern"][0]["aligned_signed_gradient_cosine"]-1)<1e-8
            assert abs(a["within_surface_pattern"][1]["aligned_signed_gradient_cosine"]-1)<1e-8
            assert b["color"]["mean_oklab_distance"] > .15
            assert b["whole_frame_pattern"][1]["dominant_axis_difference_deg"] > 65
            assert abs(b["whole_frame_pattern"][1]["aligned_signed_gradient_cosine"]) < .2
            assert c["color"]["mean_oklab_distance"] > .15
            assert c["whole_frame_pattern"][1]["aligned_signed_gradient_cosine"] < .2
            if cam == CAM:
                # Identical marginal color distribution, deliberately incompatible placement.
                assert np.allclose(b["color"]["reference_mean_oklab"],
                    b["color"]["native_mean_oklab"],atol=3e-3,rtol=0)
            assert a["reference_regions"][0]["reference_region"] == "upper panel"
            for key, info in a["artifacts"].items():
                p = out/info["file"]
                assert sha256(p.read_bytes()).hexdigest() == info["png_sha256"]
                with Image.open(p) as im:
                    assert sha256(im.convert("RGBA").tobytes()).hexdigest() == info["decoded_rgba_sha256"]
            assert a["artifacts"]["reference-albedo"]["decoded_rgba_sha256"] == a[
                "artifacts"]["native-albedo"]["decoded_rgba_sha256"]
            assert a["artifacts"]["reference-albedo"]["decoded_rgba_sha256"] != a[
                "artifacts"]["reference-controlled-shade"]["decoded_rgba_sha256"]
        with self.assertRaisesRegex(ValueError,"new or empty"):
            compare_scenes(src,src,cameras=(CAM,),out_dir=out,width=128,height=106)


    def test_unknown_color_occludes_known_background_and_is_never_scored(self):
        p,uv = quad()
        front,_ = quad(5,20)
        red = Material("red","factor_only",(.7,.1,.1,1))
        unknown = Material("unknown texture binding","unknown",None,alpha_mode="OPAQUE")
        a = Scene((TriangleBatch(p,red),))
        b = Scene((TriangleBatch(p,red),TriangleBatch(front,unknown)))
        frame = raster(b,CAM,128,106)
        assert frame.state[53,64] == COLOR_UNKNOWN
        assert frame.depth[53,64] == 5
        row = compare_scenes(a,b,cameras=(CAM,),width=128,height=106)["views"]["plan"]
        assert row["native"]["color_unresolved_px"] == 40*40
        assert row["geometry_only"]["projected_mesh_silhouette_iou"] == 1
        assert row["base_color_support"]["matched_px"] == 100*100-40*40
        assert row["color"]["mean_oklab_distance"] == 0
        unknown_scene = Scene((TriangleBatch(p,Material("alpha unbound","unknown",None,alpha_mode=None)),))
        row = compare_scenes(a,unknown_scene,cameras=(CAM,),width=128,height=106)["views"]["plan"]
        assert row["status"] == "abstain_insufficient_common_observation"
        assert row["geometry_only"]["unresolved_visibility_union_px"] == 100*100
        assert row["geometry_only"]["resolved_visibility_iou_where_both_visibility_known"] is None
        assert row["color"] is None and row["whole_frame_pattern"] is None


    def test_alpha_cutout_and_conservative_blend_and_coincident(self):
        p,uv = quad()
        front,fuv = quad(5)
        red = Material("red","factor_only",(1,0,0,1))
        alpha = np.full((8,8,4),255,dtype=np.uint8)
        alpha[:,:4,3] = 0
        cutout = Material("cut","textured",texture=Texture(alpha,"clamp","clamp","nearest"),
                          alpha_mode="MASK",alpha_cutoff=.5)
        # Render order should not turn an alpha hole into the front surface.
        a = Scene((TriangleBatch(front,cutout,fuv),TriangleBatch(p,red)))
        f = raster(a,CAM,128,106)
        assert f.state[53,35] == f.state[53,88] == SUPPORTED
        assert f.depth[53,35] == 0 and f.depth[53,88] == 5
        assert tuple(f.rgb_linear[53,35]) == (1,0,0)
        assert tuple(f.rgb_linear[53,88]) == (1,1,1)
        blend = Material("tint","factor_only",(0,1,0,.6),alpha_mode="BLEND")
        f = raster(Scene((TriangleBatch(p,red),TriangleBatch(front,blend))),CAM,128,106)
        assert f.state[53,64] == BLENDED and f.depth[53,64] == 5
        green = Material("green","factor_only",(0,1,0,1))
        f = raster(Scene((TriangleBatch(p,red),TriangleBatch(p,green))),CAM,128,106)
        assert f.state[53,64] == COINCIDENT
        f = raster(Scene((TriangleBatch(p,Material("unproven","unknown",None,alpha_mode=None)),)),
                   CAM,128,106)
        assert f.state[53,64] == ALPHA_UNKNOWN
        no_uv = Material("declared image","textured",texture=Texture(alpha))
        f = raster(Scene((TriangleBatch(p,no_uv),)),CAM,128,106)
        assert f.state[53,64] == COLOR_UNKNOWN
        no_visible = Material("cutoff over one","textured",texture=Texture(alpha),
                              alpha_mode="MASK",alpha_cutoff=1.1)
        f = raster(Scene((TriangleBatch(p,no_visible,uv),)),CAM,128,106)
        assert f.state[53,64] == 0 and np.isfinite(f.mesh_depth[53,64])


    def test_clipped_or_depth_mismatched_view_never_becomes_complete(self):
        a = scene(striped(),extent=50)
        b = scene(striped(),z=48,extent=50)
        row = compare_scenes(a,b,cameras=(CAM,),width=128,height=106)["views"]["plan"]
        assert row["geometry_only"]["projected_mesh_silhouette_iou"] == 1
        assert row["geometry_only"]["median_abs_depth_delta_on_front_overlap_cm"] == 48
        assert row["color"] is None and row["base_color_support"]["matched_px"] == 0
        clipped = Camera("wide-subject",(0,0,1),(0,1,0),(0,0,0),80.)
        row = compare_scenes(a,a,cameras=(clipped,),width=128,height=106)["views"]["wide-subject"]
        assert row["status"] == "partial_view_clipped"
        assert not row["reference"]["completely_framed"]
        assert row["color"]["mean_oklab_distance"] == 0  # only the clipped observation


    def test_controlled_camera_projects_exactly_like_editor_camera(self):
        target = np.array([39.,81.,17.])
        for delta in [(23,-321,177),(0,0,700),(0,0,-700)]:
            w,h = 183,121
            eye = (target+delta).tolist()
            pose = {"eye_cm":eye,"target_cm":target.tolist(),"ortho_height_cm":120.,"clip_cm":[2.,1600.]}
            camera, = to_cameras([{"name":"check",**pose}],w,h)
            rec,_ = camera_record(pose,(w,h))
            local = np.array([[12,7,11],[-10,0,-18],[16,-20,2],[2,3,10]])
            points = target+local
            view = np.c_[points[:,[0,2,1]]/100,np.ones(len(points))] @ np.linalg.inv(rec["matrix"]).T
            left,right,bottom,top,near,far = rec["planes"]
            pixels = np.c_[(view[:,0]-left)*w/(right-left),(top-view[:,1])*h/(top-bottom)]
            actual = (local @ camera.basis().T)[:,:2] * w / camera.width_cm + (w/2,h/2)
            assert np.max(abs(actual-pixels)) < 1e-10
            depth = local @ camera.basis()[2]
            off = np.linalg.norm(np.asarray(delta,float))
            assert np.allclose(camera.depth_interval_cm,[off-far*100,off-near*100],atol=1e-10)
            assert np.allclose((off-depth)/100,-view[:,2],atol=1e-10)


if __name__ == "__main__":
    unittest.main()
