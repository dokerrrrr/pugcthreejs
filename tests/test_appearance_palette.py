"""Deterministic face-sampling checks, plus native integration with the optional full packs."""
from pathlib import Path
from types import SimpleNamespace
import os
from unittest import SkipTest, TestCase

try:
    import numpy as np
    import PIL  # noqa: F401
except ModuleNotFoundError as exc:
    raise SkipTest("Install the [geometry] extra for appearance tests.") from exc

from pugc_toolkit.appearance_palette import (
    NativeAppearance, _Faces, _describe, _facing_mask, _lab, _sample, appearance_distance, rank_reference,
)


def _quad(length=100, z=0.):
    return np.array([[[0., 0., z], [length, 0., z], [length, length, z]],
                     [[0., 0., z], [length, length, z], [0., length, z]]])


def _uv(u0=0., u1=1., v0=0., v1=1.):
    return np.array([[[u0, v0], [u1, v0], [u1, v1]], [[u0, v0], [u1, v1], [u0, v1]]])


class NativeAppearanceTests(TestCase):
    def test_sampling_reads_face_uv_not_atlas_mean_and_respects_linear_filter(self):
        atlas = np.array([[[255, 0, 0, 255], [0, 0, 255, 255]],
                          [[255, 0, 0, 255], [0, 0, 255, 255]]], dtype=np.uint8)
        a = _Faces(_quad(), _uv(.23, .27), "red island", atlas, "textured")
        b = _Faces(_quad(), _uv(.73, .77), "blue island", atlas, "textured")
        c = appearance_distance(_describe([a]), _describe([b]))
        assert c["palette_loss"] > .05
        assert c["status"] == "observed"
        assert _describe([a])["hue_fraction"] != _describe([b])["hue_fraction"]
        center = _Faces(_quad(), _uv(.5, .5), "texel boundary", atlas, "textured")
        assert np.allclose(_sample(center, np.array([0]), np.array([[1., 0., 0.]]))[0][0],
                           _lab(np.array([[.5, 0., .5]]))[0])


    def test_area_coverage_reports_unknown_by_area_not_slot_count(self):
        red = _Faces(_quad(100), None, "known", None, "factor_only", factor=(1., 0., 0., 1.))
        missing = _Faces(_quad(50, 30), None, "missing", None, "unknown")
        a, b = _describe([red]), _describe([red, missing])
        assert b["supported_area_fraction"] == .8
        assert b["slots"][1]["observed_area_fraction"] == 0
        assert appearance_distance(a, b)["score"] is None
        assert appearance_distance(a, b)["status"] == "insufficient_evidence"


    def test_same_rgb_histogram_distinguishes_world_spacing_at_measurable_lag(self):
        a = np.full((64, 64, 4), 255, dtype=np.uint8)
        b = a.copy()
        a[:, :32, :3] = 0
        b[:, np.arange(64) % 4 < 2, :3] = 0
        scale = _quad(128)
        fine = _describe([_Faces(scale, _uv(), "fine", b, "textured", sampling="nearest")])
        coarse = _describe([_Faces(scale, _uv(), "coarse", a, "textured", sampling="nearest")])
        comparison = appearance_distance(coarse, fine)
        assert comparison["palette_loss"] == 0
        assert comparison["detail_loss"] > .05 and comparison["score"] > .02


    def test_directional_scale_detects_equal_histogram_rotated_stripes(self):
        stripe = np.full((64, 64, 4), 255, dtype=np.uint8)
        stripe[:, np.arange(64) % 8 < 4, :3] = 0
        coords, uv = _quad(128), _uv()
        horizontal = _describe([_Faces(coords, uv, "x", stripe, "textured", sampling="nearest")])
        vertical = _describe([_Faces(coords, uv, "y", np.rot90(stripe), "textured", sampling="nearest")])
        comparison = appearance_distance(horizontal, vertical)
        assert comparison["palette_loss"] == 0
        assert comparison["directional_detail_loss"] > .05
        assert horizontal["detail_lags_cm"][1]["directional_cm"]["x"]["delta_oklab_p50_p90"][1] > .9
        assert horizontal["detail_lags_cm"][1]["directional_cm"]["y"]["delta_oklab_p50_p90"][1] == 0

    def test_cutout_excludes_transparent_samples_instead_of_counting_hidden_color(self):
        atlas = np.array([[[255, 0, 0, 255], [0, 0, 255, 0]]], dtype=np.uint8)
        patch = _Faces(_quad(), _uv(), "cutout", atlas, "textured",
                       alpha_mode="mask", sampling="nearest")
        observed = _describe([patch])
        solid = _describe([_Faces(_quad(), None, "red", None, "factor_only", factor=(1., 0., 0., 1.))])
        assert .45 < observed["masked_fraction_of_supported_samples"] < .55
        assert appearance_distance(solid, observed)["palette_loss"] == 0
        assert observed["visible_supported_sample_count"] >= 128


    def test_native_uv_origin_and_facing_plane(self):
        geo = SimpleNamespace(triangle_uvs=np.array([[[.2, .9], [.7, .5], [.6, .1]]]))
        assert np.allclose(NativeAppearance.uv_for_geometry(geo), np.array([[[.2, .1], [.7, .5], [.6, .9]]]))
        assert np.all(_facing_mask(_quad(), "+z"))
        assert not np.any(_facing_mask(_quad(), "-z"))


def _packs():
    directory = os.environ.get("PUGCTHREEJS_ASSET_DIR")
    if not directory:
        raise SkipTest("Set PUGCTHREEJS_ASSET_DIR to run pinned full native pack tests.")
    p = Path(directory)
    return {"meshes": p / "ugc_meshes_all.zip", "textures": p / "PUGC_Textures_Ready.zip"}


def _native_reference(native, oid):
    """In-memory calibration specimen, not independent cross-game validation."""
    geo = native.geometry(oid)
    xyz = (geo.vertices[geo.triangles].astype(float)*100).tolist()
    uv = native.uv_for_geometry(geo).tolist()
    names = [""] * len(xyz)
    rows = native.materials(oid)
    mats = {}
    for section in geo.sections:
        name = section.material
        names[section.first_triangle:section.first_triangle + section.triangle_count] = [name] * section.triangle_count
        base = rows[name]
        texture = SimpleNamespace(rgba=base.texture, sha256=base.evidence.get("texture_sha256"), name=base.entry,
                                  filter="linear", wrap_s="repeat", wrap_t="repeat") if base.texture is not None else None
        mats[name] = SimpleNamespace(name=name, texture=texture, alpha_mode=base.alpha_mode, status=base.status,
                                     base_color_factor_linear=(1., 1., 1., 1.), alpha_cutoff=base.alpha_cutoff,
                                     reason=base.evidence.get("reason"))
    part = {"id": "r00001", "name": "colored gas cylinder", "material": "",
            "vertices_cm": (geo.vertices.astype(float)*100).tolist(),
            "faces": geo.triangles.tolist(), "obb": {"yaw_deg": 0.}}
    scene = SimpleNamespace(triangles=[SimpleNamespace(role_key="r00001", vertices_cm=p, uv=u, material_id=n,
                                                       vertex_rgba_linear=None)
                                       for p, u, n in zip(xyz, uv, names, strict=True)],
                            materials=mats, geometry_ref={"parts": [part]}, geometry_sha256="calibration",
                            evidence={"kind": "native_control_not_independent_source"})
    return scene


class NativeFullPackTests(TestCase):
    def test_full_packs_distinguish_same_shape_candidate_and_unknown_stock(self):
        packs = _packs()
        with NativeAppearance(**packs) as native:
            assert native.identity["canonical_mesh_pack"] and native.identity["canonical_texture_pack"]
            blue, red, unknown = [native.describe(oid) for oid in (16154, 16155, 12093)]
            assert blue["supported_area_fraction"] == red["supported_area_fraction"] == 1
            assert blue["slots"][0]["evidence"]["texture_sha256"] != red["slots"][0]["evidence"]["texture_sha256"]
            dims = [np.ptp(native.geometry(oid).vertices, axis=0) for oid in (16154, 16155)]
            assert np.max(np.abs(dims[0] - dims[1])) < .02
            assert appearance_distance(blue, blue)["score"] == 0
            assert appearance_distance(blue, red)["score"] > .07
            assert appearance_distance(blue, unknown)["score"] is None
            assert unknown["supported_area_fraction"] < .90


    def test_full_packs_rank_geometry_then_color_and_hard_weight(self):
        packs = _packs()
        with NativeAppearance(**packs) as native:
            scene = _native_reference(native, 16154)
        out = rank_reference(scene, "r00001", object_ids=[16155, 16154, 10412], limit=3, **packs)
        assert out["status"] == "observed_matches"
        assert [x["objectId"] for x in out["candidates"]] == [16154, 16155]
        assert out["candidates"][0]["appearance_score"] == 0
        assert out["candidates"][1]["appearance_score"] > .07
        assert out["eligibility"]["geometry_excluded"][0]["objectId"] == 10412
        budget = rank_reference(scene, "r00001", object_ids=[16154, 16155], per_prop_weight=0, **packs)
        assert budget["status"] == "unavailable"
        assert budget["eligibility"]["excluded_counts"] == {"per_prop_weight": 2}

    def test_full_packs_compare_construction_pieces_when_whole_floor_fit_fails(self):
        from pugc_toolkit.appearance_palette import compare_piece_finishes
        from pugc_toolkit.appearance_source import load_surface_scene

        packs = _packs()
        source = Path(__file__).resolve().parents[1] / "examples/appearance-trials/D/reference.glb"
        scene = load_surface_scene(source, units_cm=100, up_axis="Y", split=False)
        fit = rank_reference(scene, "r00001", object_ids=[13004, 13011], facing="+z", **packs)
        assert fit["status"] == "unavailable"
        finish = compare_piece_finishes(scene, "r00001", object_ids=[13004, 13011], facing="+z", **packs)
        assert finish["status"] == "observed_finishes"
        assert [row["objectId"] for row in finish["candidates"]] == [13011, 13004]
        assert all(row["finish"]["textured_area_fraction"] == 1
                   and "compose_add" not in row and "geometry_score" not in row for row in finish["candidates"])
        finer, rougher = [row["appearance_comparison"] for row in finish["candidates"]]
        assert finer["palette_loss"] > rougher["palette_loss"]
        assert finer["detail_loss"] < rougher["detail_loss"]

    def test_full_packs_finish_only_building_scale_gate(self):
        from pugc_toolkit.appearance_palette import compare_piece_finishes

        packs = _packs()
        with NativeAppearance(**packs) as native:
            scene = _native_reference(native, 16154)
        out = compare_piece_finishes(scene, "r00001", object_ids=[10412, 16154],
                                     native_scale=(1., .5, 1.), **packs)
        assert out["eligibility"]["excluded_object_ids"] == {"10412": "building_requires_native_scale"}
        assert out["candidates"][0]["objectId"] == 16154
        assert out["candidates"][0]["recommendation"] == "finish_only_review"
