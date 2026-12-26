"""Original miniature Source1 VBSP21/studio fixtures, no commercial content."""
from io import BytesIO
import json
import lzma
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

from pugc_toolkit.reflevel import read_level
from pugc_toolkit.refvbsp import measure_packed_models
from pugc_toolkit import refstudio


NAME = "models/test/packed.mdl"
OUTSIDE = "models/test/external.mdl"
FACE = "<HbBi4h4Bif5i2HI"


def _pack(fmt, *rows):
    return b"".join(struct.pack(fmt, *row) for row in rows)


def _mdl_minimal(*, version=49):
    raw = bytearray(152)
    struct.pack_into("<4s2I", raw, 0, b"IDST", version, 42)
    struct.pack_into("<I", raw, 76, len(raw))
    struct.pack_into("<6f", raw, 128, -2, -1, 0, 3, 4, 1)
    return bytes(raw)


def _studio(positions=None, faces=None):
    # A tetrahedron by default, one static bodypart/model/mesh, one material.
    positions = positions or [(0.,0.,0.),(2.,0.,0.),(0.,3.,0.),(0.,0.,4.)]
    faces = faces or [(0,2,1),(0,1,3),(1,2,3),(0,3,2)]
    assert len(positions)==4
    indices_list = [j for face in faces for j in face]
    nindices = len(indices_list)
    body, model, mesh, texture, string = 240, 256, 404, 520, 584
    mdl = bytearray(string + 7)
    struct.pack_into("<4s2I", mdl, 0, b"IDST", 49, 151)
    struct.pack_into("<I", mdl, 76, len(mdl))
    struct.pack_into("<6fI", mdl, 128, *(min(x) for x in zip(*positions)), *(max(x) for x in zip(*positions)), 0x10)
    struct.pack_into("<2i", mdl, 204, 1, texture)
    struct.pack_into("<2i", mdl, 232, 1, body)
    struct.pack_into("<4i", mdl, body, 0, 1, 1, model-body)
    struct.pack_into("<4i", mdl, model + 72, 1, mesh-model, 4, 0)
    struct.pack_into("<4i", mdl, mesh, 0, model-mesh, 4, 0)
    struct.pack_into("<i", mdl, texture, string-texture)
    mdl[string:] = b"clay01\0"

    vvd = struct.pack("<4s15I", b"IDSV", 4, 151, 1, 4, 0, 0, 0, 0, 0, 0, 0, 0, 64, 64, 0)
    vvd += _pack("<16x3f20x", *positions)

    # VTX v7/MDL49 group and strip retain the two extra topology integers.
    body, model, lod, mesh, group, strip, vertices, indices = (36, 44, 52, 64, 73, 106, 141, 177)
    vtx = bytearray(indices + 2*nindices)
    struct.pack_into("<i", vtx, 0, 7)
    struct.pack_into("<5I", vtx, 16, 151, 1, 0, 1, body)
    struct.pack_into("<2i", vtx, body, 1, model-body)
    struct.pack_into("<2i", vtx, model, 1, lod-model)
    struct.pack_into("<2if", vtx, lod, 1, mesh-lod, 0.)
    struct.pack_into("<2iB", vtx, mesh, 1, group-mesh, 0)
    struct.pack_into("<6iB2i", vtx, group, 4, vertices-group, nindices, indices-group, 1, strip-group, 0, 0, 0)
    struct.pack_into("<4ihB4i", vtx, strip, nindices, 0, 4, 0, 0, 1, 0, 0, 0, 0)
    for i in range(4):
        struct.pack_into("<H", vtx, vertices + i*9 + 4, i)
    struct.pack_into(f"<{nindices}H", vtx, indices, *indices_list)
    return bytes(mdl), vvd, bytes(vtx)


def _lzma(data):
    filt = {"id": lzma.FILTER_LZMA1, "dict_size": 4096, "lc": 3, "lp": 0, "pb": 2}
    raw = lzma.compress(data, format=lzma.FORMAT_RAW, filters=[filt])
    return struct.pack("<4sIIBI", b"LZMA", len(data), len(raw), 0x5d, 4096) + raw


def _sprp(placements=None):
    placements = placements or [(NAME,(10.,20.,30.),90.,1.5),(OUTSIDE,(5.,5.,5.),0.,2.)]
    labels=list(dict.fromkeys(row[0] for row in placements))
    models = _pack("<128s", *((label.encode(),) for label in labels))
    leafs = struct.pack("<IH", 1, 0)
    props = []
    for label, origin, yaw, scale, *solid_hint in placements:
        i=labels.index(label)
        row = bytearray(80)
        solid=solid_hint[0] if solid_hint else 6
        struct.pack_into("<6f3H2Bi", row, 0, *origin, 0., yaw, 0., i, 0, 1, solid, 1, 0)
        struct.pack_into("<f", row, 76, scale)
        props.append(row)
    return struct.pack("<I", len(labels)) + models + leafs + struct.pack("<I", len(props)) + b"".join(props)


def _fixture(*, compression=False, compressed_props=False, version=11, bad_disp=False,
             light=7, with_pak=True, placements=None, assets=None, without_phy=(), pak_extra=()):
    positions = [(0., 0., 0.), (0., 4., 0.), (4., 4., 0.), (4., 0., 0.)]
    face = lambda tex, disp: (0, 0, 1, 0, 4, tex, disp, -1, 255, 255, 255, 255, -1, 16.,
                              0, 0, 15, 15, -1, 0, 0, 1)
    disp = bytearray(176)
    struct.pack_into("<3f3i", disp, 0, 0., 0., 0., 0, 0, 2)
    struct.pack_into("<H", disp, 36, 1 if bad_disp else 0)
    entity = (b'{"classname" "worldspawn"}\n'
              b'{"classname" "func_brush" "model" "*1" "origin" "8 2 3" "angles" "0 90 0"}\0')
    tex_axes = (1., 0., 0., 0., 0., 1., 0., 0.) + (0.,)*8
    pak_data = BytesIO()
    with zipfile.ZipFile(pak_data, "w", zipfile.ZIP_DEFLATED) as pak:
        for name, data in pak_extra:
            pak.writestr(name, data)
        for label, (mdl, vvd, vtx) in (assets or {NAME:_studio()}).items():
            pak.writestr(label, mdl)
            if vvd is not None:pak.writestr(label[:-4] + ".vvd", vvd)
            if vtx is not None:pak.writestr(label[:-4] + ".dx90.vtx", vtx)
            if label not in without_phy:
                pak.writestr(label[:-4] + ".phy", b"not parsed")
    lumps = {
        0: entity,
        1: struct.pack("<4fi", 0., 0., 1., 0., 2),
        2: struct.pack("<3f5i", 0.1, 0.2, 0.3, 0, 16, 16, 16, 16),
        3: _pack("<3f", *positions),
        6: _pack("<16f2i", (*tex_axes, 0, 0), (*tex_axes, 0x80, 0)),
        light: _pack(FACE, face(0, 0), face(1, -1), face(0, -1)),
        12: _pack("<2H", (0, 0), (0, 1), (1, 2), (2, 3), (3, 0)),
        13: _pack("<i", (1,), (2,), (3,), (4,)),
        14: _pack("<9f3i", (0.,)*9 + (0, 0, 2), (0.,)*9 + (0, 2, 1)),
        26: bytes(disp),
        33: _pack("<5f", *((1., 0., 1., 3., 0.) if i == 11 else (0.,)*5 for i in range(25))),
        43: b"test/stone\0",
        44: struct.pack("<i", 0),
        48: bytes(64),
    }
    if with_pak:
        lumps[40] = pak_data.getvalue()
    header = bytearray(1036)
    struct.pack_into("<4sI", header, 0, b"VBSP", 21)
    struct.pack_into("<i", header, 1032, 654)
    body = bytearray()
    for number in sorted({*lumps, 35}):
        offset, declared = 1036 + len(body), 0
        if number == 35:
            props = _sprp(placements)
            raw = _lzma(props) if compressed_props else props
            data = struct.pack("<I4sHHII", 1, b"prps", int(compressed_props), version,
                               offset + 20, len(props) if compressed_props else len(raw)) + raw
        else:
            data = lumps[number]
            if compression and number == 3:
                declared, data = len(data), _lzma(data)
        struct.pack_into("<4I", header, 8 + 16*number, offset, len(data), int(number == light), declared)
        body += data
    return bytes(header + body)


class VbspTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "fixture.bsp"

    def read(self, data=None, **options):
        self.path.write_bytes(_fixture() if data is None else data)
        return read_level(self.path, **options)

    def test_static_evidence_and_displacement_uv(self):
        result = self.read(_surfaces=True)
        self.assertEqual(result["units_cm"], 2.54)
        self.assertEqual(result["up_axis"], "Z")
        terrain, brush = result["parts"]
        self.assertEqual(terrain["name"], "world/displacement:0")
        self.assertEqual(len(terrain["faces"]), 32)
        self.assertEqual(terrain["vertices"][11], [4, 2, 3])
        self.assertEqual(terrain["_level_surface"]["uv"][11], (1/16, 2/16))
        self.assertEqual(terrain["_level_surface"]["kind"], "displacement")
        self.assertEqual(brush["name"], "brushmodel:1/func_brush/face:2")
        for actual, expected in zip(brush["vertices"][1], (4, 2, 3)):
            self.assertAlmostEqual(actual, expected)
        report = result["level_evidence"]
        self.assertEqual(report["map_revision"], 654)
        self.assertEqual(report["omissions"]["control_or_sky_faces"], 1)
        self.assertEqual(report["materials"][0]["render_triangles"], 34)
        self.assertEqual(report["materials"][0]["declared_texture_size_px"], (16, 16))
        a, b = report["static_props"]
        self.assertEqual(a["geometry_status"], "declared_bounds_only")
        self.assertEqual(a["scale"], 1.5)
        self.assertEqual(a["embedded_companions"], {"vvd": True, "vtx": True, "phy": True})
        self.assertEqual(a["bounds_evidence"]["local_bounds"], [(0., 0., 0.), (2., 3., 4.)])
        self.assertEqual(a["bounds_source"], [[5.5, 20., 30.], [10., 23., 36.]])
        self.assertEqual(b["model_status"], "external_model_not_supplied")
        self.assertNotIn("bounds_source", b)
        self.assertNotIn("part_names", a)

    def test_explicit_obj_is_pose_placed_without_fake_mesh_for_others(self):
        mesh = self.path.with_suffix(".obj")
        mesh.write_text("v 0 0 0\nv 4 0 0\nv 0 3 1\nf 1 2 3\n", encoding="ascii")
        result = self.read(model_files={OUTSIDE.upper(): mesh})
        posed = result["parts"][-1]
        self.assertEqual(posed["name"], "sprp:1/mesh:0")
        a, b = result["level_evidence"]["static_props"]
        self.assertEqual(a["geometry_status"], "declared_bounds_only")
        self.assertEqual(b["geometry_status"], "supplied_mesh")
        self.assertEqual(b["bounds_source"], [[5., 5., 5.], [13., 11., 7.]])
        self.assertEqual(posed["faces"], [[0, 1, 2]])
        self.assertEqual(posed["vertices"][2], [5., 11., 7.])

    def test_compressed_lump_compressed_props_and_hdr_fallback(self):
        result = self.read(_fixture(compression=True, compressed_props=True, light=58))
        e = result["level_evidence"]
        self.assertEqual(e["face_lump"], 58)
        self.assertEqual(e["counts"]["static_prop_placements"], 2)
        self.assertEqual(result["parts"][0]["vertices"][11], [4, 2, 3])

    def test_large_file_uses_small_selected_bounded_reads(self):
        self.path.write_bytes(_fixture())
        with self.path.open("r+b") as out:
            out.truncate(300 * (1 << 20))
        result = read_level(self.path)
        io = result["level_evidence"]["io"]
        self.assertEqual(io["file_bytes"], 300 * (1 << 20))
        self.assertLess(io["adapter_bytes_read"], 10_000)

    def test_unsupported_props_do_not_make_up_a_stride(self):
        evidence = self.read(_fixture(version=10))["level_evidence"]
        self.assertEqual(evidence["static_prop_lump"]["status"], "unsupported_version")
        self.assertEqual(evidence["static_props"], [])

    def test_malformed_lumps_and_false_displacement_map_face_reject(self):
        with self.assertRaisesRegex(ValueError, "lump .* is out of bounds"):
            self.read(_fixture()[:-3])
        with self.assertRaisesRegex(ValueError, "mismapped MapFace"):
            self.read(_fixture(bad_disp=True))
        raw = bytearray(_fixture(compression=True))
        offset, = struct.unpack_from("<I", raw, 8 + 3*16)
        struct.pack_into("<I", raw, offset + 13, 2**31)
        with self.assertRaisesRegex(ValueError, "LZMA size/dictionary"):
            self.read(raw)

    def test_pak_model_geometry_is_an_explicit_bounded_measurement(self):
        self.path.write_bytes(_fixture())
        report = measure_packed_models(self.path, [NAME, OUTSIDE], max_components=1)
        measured, missing = report["models"]
        self.assertEqual(measured["status"], "measured_render_mesh")
        self.assertEqual(measured["local_bounds_source"], [[0., 0., 0.], [2., 3., 4.]])
        self.assertEqual(measured["triangle_count"], 4)
        self.assertEqual(measured["collision_solidity"], "not_measured")
        self.assertEqual(measured["components"][0]["materials"], {"clay01": 4})
        self.assertTrue(measured["components"][0]["closed_by_edge_incidence"])
        self.assertTrue(measured["packed_phy_exists"])
        self.assertEqual(missing["status"], "missing_packed_studio_files")

    def test_pak_selection_reports_missing_and_rejects_unbounded_work(self):
        self.path.write_bytes(_fixture(with_pak=False))
        report = measure_packed_models(self.path, [NAME])
        self.assertEqual(report["pak_directory_status"], "not_present")
        with self.assertRaisesRegex(ValueError, "1 to 32"):
            measure_packed_models(self.path, [NAME] * 33)

    def test_selected_packed_mesh_uses_actual_pose_and_material_without_affecting_others(self):
        result = self.read(packed_models=[NAME, OUTSIDE, "models/test/absent.mdl"])
        evidence = result["level_evidence"]
        self.assertEqual([x["status"] for x in evidence["packed_model_selection"]],
                         ["placed_render_mesh","missing_packed_studio_files","no_matching_static_placement"])
        prop, external = evidence["static_props"]
        self.assertEqual(prop["geometry_status"], "packed_render_mesh")
        self.assertEqual(external["geometry_status"], "placement_only")
        self.assertEqual(prop["bounds_source"], [[5.5,20.,30.],[10.,23.,36.]])
        self.assertEqual(prop["bounds_evidence"]["kind"], "packed_lod0_mesh_vertex_bounds")
        self.assertEqual(set(prop["bounds_evidence"]["asset_sha256"]), {"mdl","vvd","vtx"})
        self.assertEqual(prop["part_names"],["sprp:0/mesh:0"])
        mesh = result["parts"][-1]
        self.assertEqual(mesh["material"], "clay01")
        self.assertEqual(len(mesh["faces"]), 4)

    def test_named_selection_rejects_patterns_duplicates_and_ambiguity(self):
        with self.assertRaisesRegex(ValueError, "exact"):
            self.read(packed_models=["models/test/*.mdl"])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.read(packed_models=[NAME, NAME.upper()])
        with self.assertRaisesRegex(ValueError, "same packed model"):
            self.read(packed_models=[NAME], model_files={NAME:self.path.with_suffix(".mdl")})

    def test_reference_import_cli_packed_model_is_opt_in_canonical_reference(self):
        from pugc_toolkit.refscene import read_ref
        self.path.write_bytes(_fixture())
        base = self.path.parent / "base.ref.json.gz"
        packed = self.path.parent / "packed.ref.json.gz"
        repo = Path(__file__).resolve().parents[1]

        def cli(out,*opts):
            proc = subprocess.run([sys.executable,"-m","pugc_toolkit","--agent","reference","import",
                                   str(self.path),"--out",str(out),"--origin-cm","100","200","300",
                                   "--yaw-deg","90","--mirror-x",*opts],
                                  cwd=repo,check=True,capture_output=True,text=True)
            return json.loads(proc.stdout)["data"]

        default_summary = cli(base)
        selected_summary = cli(packed,"--packed-model",NAME,"--packed-model",OUTSIDE)
        self.assertEqual(default_summary["triangles"], 34)
        self.assertNotIn("packed_model_selection",default_summary)
        self.assertEqual(selected_summary["triangles"], 38)
        self.assertEqual(selected_summary["packed_model_selection"][1]["status"],"missing_packed_studio_files")
        default, selected = read_ref(base), read_ref(packed)
        self.assertEqual(default["source"]["sha256"], selected["source"]["sha256"])
        self.assertNotEqual(default["geometry_sha256"], selected["geometry_sha256"])
        self.assertEqual(default["level_evidence"]["static_props"][0]["geometry_status"],"declared_bounds_only")
        original, = [p for p in selected["parts"] if p["name"] == "sprp:0/mesh:0"]
        self.assertEqual(original["bounds_cm"], [[41.58,174.6,376.2],[49.2,186.03,391.44]])
        self.assertEqual(sorted(x.suffix for x in self.path.parent.iterdir()), [".bsp",".gz",".gz"])

    def test_packed_roi_is_aligned_and_uses_real_render_mesh(self):
        from pugc_toolkit.refscene import build
        self.path.write_bytes(_fixture())
        r=build(self.path, origin_cm=(100,200,300),mirror_x=True,yaw_deg=90,
                packed_roi=(40,170,370,50,188,393),packed_roi_context_cm=0)
        e=r["level_evidence"]
        self.assertEqual(e["static_props"][0]["geometry_status"],"packed_render_mesh")
        self.assertEqual(e["static_props"][1]["geometry_status"],"placement_only")
        self.assertEqual(e["packed_roi_selection"]["placed_render_mesh_instances"],1)
        self.assertEqual(e["packed_roi_selection"]["unknown_size_origins_outside_scope"],1)
        with self.assertRaisesRegex(ValueError,"either"):
            build(self.path,packed_roi=(0,0,0,20,20,20),packed_models=[NAME])
        with self.assertRaisesRegex(ValueError,"positive extents"):
            build(self.path,packed_roi=(3,0,0,2,20,20))

    def test_roi_doors_windows_floor_context_and_partial_assets(self):
        from pugc_toolkit.refscene import build
        labels=["models/test/"+s+".mdl" for s in ("door","window","floor","partial","external")]
        door,window,floor,partial,external=labels
        face=[(0,1,2),(0,2,3)]
        assets={
            door:_studio([(0,0,0),(20,0,0),(20,0,120),(0,0,120)],face),
            window:_studio([(-40,0,0),(0,0,0),(0,0,30),(-40,0,30)],face),
            floor:_studio([(0,0,0),(50,0,0),(50,50,0),(0,50,0)],face),
            partial:(_studio()[0],None,None),
        }
        placements=[(door,(20,10,0),0,1),(window,(120,40,100),0,1),
                    (floor,(0,0,0),0,1),(floor,(150,0,0),0,1),(floor,(500,0,0),0,1),
                    (partial,(20,20,0),0,1),(external,(25,20,0),0,1)]
        self.path.write_bytes(_fixture(placements=placements,assets=assets))
        r=build(self.path,units_cm=1,packed_roi=(0,0,0,100,100,200),packed_roi_context_cm=60)
        e=r["level_evidence"];props=e["static_props"]
        self.assertEqual([p["geometry_status"] for p in props],
            ["packed_render_mesh"]*4+["declared_bounds_only","declared_bounds_only","placement_only"])
        self.assertEqual(props[1]["packed_roi"]["zone"],"core") # origin outside, real header intersects
        self.assertEqual(props[3]["packed_roi"]["zone"],"context")
        self.assertNotIn("packed_roi",props[4])
        self.assertEqual(e["packed_roi_selection"]["status_counts_by_zone"]["core"]["missing_packed_studio_files"],2)
        posed=[p for p in r["parts"] if p["name"].startswith("sprp:")]
        self.assertEqual(len(posed),4)
        self.assertTrue(all(len(p["faces"])==2 for p in posed)) # not 12-triangle box proxies
        self.assertEqual(e["packed_roi_selection"]["known_header_bounds_outside_scope"],1)
        self.assertEqual(e["packed_roi_selection"]["eligible_render_mesh_instances"],4)
        self.assertEqual(e["packed_roi_selection"]["eligible_unresolved_geometry_instances"],2)
        self.assertEqual(e["packed_roi_selection"]["final_geometry_status_by_zone"]["core"],
                         {"packed_render_mesh":3,"declared_bounds_only":1,"placement_only":1})

    def test_packed_roi_candidate_cap_is_deterministic(self):
        from pugc_toolkit.refscene import build
        labels=[f"models/test/p{j:02d}.mdl" for j in reversed(range(26))]
        assets={label:_studio() for label in labels}
        placements=[(label,(10.,10.,10.),0.,1.) for label in labels]
        self.path.write_bytes(_fixture(placements=placements,assets=assets))
        r=build(self.path,units_cm=1,packed_roi=(0,0,0,20,20,20),packed_roi_context_cm=0)
        roi=r["level_evidence"]["packed_roi_selection"]
        self.assertEqual(roi["placed_render_mesh_instances"],24)
        self.assertEqual(roi["models_not_attempted"],2)
        self.assertEqual(roi["status_counts_by_zone"]["core"]["packed_roi_model_attempt_cap"],2)
        self.assertEqual([p["model"] for p in roi["model_results"]],sorted(labels)[:24])

    def test_packed_roi_spatial_diversity_and_expanded_preset(self):
        from pugc_toolkit.refscene import build
        labels=[f"models/test/a{j:02d}.mdl" for j in range(26)]
        different="models/test/zzotherwall.mdl"
        all_labels=labels+[different]
        assets={label:_studio() for label in all_labels}
        poses=[(label,(20.,20.,20.),0.,1.) for label in labels]+[(different,(475.,475.,475.),0.,1.)]
        self.path.write_bytes(_fixture(placements=poses,assets=assets))
        opts=dict(units_cm=1,packed_roi=(0,0,0,500,500,500),packed_roi_context_cm=0)
        r=build(self.path,**opts)
        receipt=r["level_evidence"]["packed_roi_selection"]
        self.assertEqual(receipt["placed_render_mesh_instances"],24)
        self.assertIn(different,[row["model"] for row in receipt["model_results"]])
        self.assertGreaterEqual(receipt["spatial_priority"]["selected_cells_before_decode"],2)
        expanded=build(self.path,**opts,packed_roi_preset="expanded")["level_evidence"]["packed_roi_selection"]
        self.assertEqual(expanded["placed_render_mesh_instances"],27)
        self.assertEqual(expanded["limits"]["added_triangles"],180000)
        self.assertEqual(expanded["models_not_attempted"],0)

    def test_roi_cost_prioritizes_cheap_visual_mesh_without_blacklisting(self):
        from pugc_toolkit.refscene import build
        a,b="models/test/a.mdl","models/test/z.mdl"
        mdl,vvd,vtx=_studio()
        # Same geometry, distinct archive sizes. The costly valid asset
        # remains renderable; the priority uses directory bytes not its name.
        assets={a:(mdl,vvd,vtx+bytes(320000)),b:(mdl,vvd,vtx)}
        poses=[(a,(10,10,10),0,1,0),(b,(10,10,10),0,1,0)]
        self.path.write_bytes(_fixture(placements=poses,assets=assets,without_phy=(a,b)))
        r=build(self.path,units_cm=1,packed_roi=(0,0,0,20,20,20),packed_roi_context_cm=0)
        result=r["level_evidence"]["packed_roi_selection"]
        self.assertEqual(result["placed_render_mesh_instances"],2)
        self.assertEqual([row["model"] for row in result["model_results"]],[b,a])
        self.assertTrue(all(p["geometry_status"]=="packed_render_mesh" for p in r["level_evidence"]["static_props"]))

    def test_studio_rejects_wrong_asset_checksum(self):
        mdl, vvd, vtx = _studio()
        vvd = bytearray(vvd)
        struct.pack_into("<I", vvd, 8, 42)
        with self.assertRaisesRegex(ValueError, "checksum"):
            refstudio.measure(mdl, vvd, vtx)

    def test_explicit_mdl_bounds_only_not_surfaces(self):
        mdl = self.path.with_suffix(".mdl")
        mdl.write_bytes(_mdl_minimal())
        data = self.read(model_files={OUTSIDE: mdl})
        prop = data["level_evidence"]["static_props"][1]
        self.assertEqual(prop["model_status"], "explicit_local_mdl_header")
        self.assertEqual(prop["geometry_status"], "declared_bounds_only")
        self.assertEqual(prop["bounds_source"], [[1., 3., 5.], [11., 13., 7.]])
        self.assertEqual(len(data["parts"]), 2)

    def test_surface_adapter_reports_unknown_without_an_explicit_proxy(self):
        from pugc_toolkit.appearance_source import load_surface_scene
        self.path.write_bytes(_fixture())
        scene = load_surface_scene(self.path)
        self.assertEqual(scene.evidence["coverage"]["unknown"]["triangles"], 34)
        self.assertEqual(scene.evidence["triangles_with_user_diffuse_proxy"], 0)
        material, = scene.evidence["materials"]
        self.assertEqual(material["reason"], "bsp_diffuse_proxy_not_supplied")
        self.assertEqual(material["hints"]["declared_texdata_size"], (16, 16))
        self.assertIn("source_reflectivity_rgb_metadata_not_albedo", material["hints"])

    def test_local_vbsp_appearance_proxy_is_explicit_not_recovered_shader(self):
        from PIL import Image
        from pugc_toolkit.appearance_source import load_surface_scene
        self.path.write_bytes(_fixture())
        tex = self.path.with_suffix(".png")
        Image.new("RGB", (16, 16), "lime").save(tex)
        scene = load_surface_scene(self.path, texture_files={"test/stone": tex})
        self.assertEqual(scene.evidence["triangles_with_user_diffuse_proxy"], 34)
        material, = scene.evidence["materials"]
        self.assertEqual(material["hints"]["texture_provenance"], "explicit_user_diffuse_proxy")
        self.assertEqual(material["hints"]["source_shader_model"], "not reconstructed")



if __name__ == "__main__":
    unittest.main()
