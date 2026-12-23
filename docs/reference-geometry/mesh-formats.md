# Static mesh reference formats

The reader returns scene-world faces for inspection and fitting of native
props. It does **not** transfer the source meshes, textures, or materials into
the game. Nodes and their geometry-only transforms are applied once, before any
explicit reference-to-game calibration. Parts have a label, a material label
(an empty string means unassigned), local vertex arrays containing world XYZ,
and zero-based triangle indices into each array. Mirrored instances reverse
winding to keep the original facing. Faces are not welded across unrelated
groups, UV seams, or materials.

| Format | Supported static input | Axis and scale of the returned vertices |
| --- | --- | --- |
| OBJ | UTF-8 polygon faces, positive/relative indices, object/group and usemtl labels, continuation lines, simple concave polygons up to 512 corners. OBJ lines/points and external MTL (including Kd, color and textures) are not loaded; a warning lists ignored directives. Freeform geometry is not supported. | Right-handed by the Wavefront convention, but no declared up-axis or physical unit; calibrate explicitly. |
| STL | Standard binary and ASCII triangles; exact per-solid vertex welding. Binary size check handles headers beginning in solid. STL color/attribute extensions are ignored with a warning. No material identity. | No reliable axis or physical unit; calibrate explicitly. |
| glTF / GLB | glTF 2.0 triangle lists, strips and fans; indexed or not; packed, interleaved and sparse positions/indices; JSON TRS or column-major matrices; default scene and mesh instances; materials per primitive. If unspecified, the first scene (or scene-less root nodes) is used with a warning. | Right-handed, +Y up, metres. |
| COLLADA / DAE | UTF-8 COLLADA 1.4.x polygon meshes in the active visual scene, local geometry/node instances, triangles/polylist/simple polygons/strips/fans, row-serialized matrices or translate/rotate/scale, material symbols and their instance bindings. | The document's positive X/Y/Z up and unit; default Y up/metres. No change to its handedness. |
| FBX | 7.x ASCII or binary static polygon meshes with explicit valid axes, node hierarchy, geometry transforms, materials and instances. Optional source-built backend below. | Normalized to right-handed +Y up/metres using file unit metadata, not guessed modeller units. |

For glTF materials, a part can carry the following **appearance hint**, not a
rendered color:

~~~json
{
  "material_name": "plaster",
  "base_color_rgba": [0.8, 0.65, 0.4, 1],
  "base_color_space": "linear-srgb",
  "texture_present": false
}
~~~

RGB factors are linear-sRGB and alpha is linear; omitted factors are glTF's
default [1,1,1,1]. If a base-color texture is declared, white can be only the
texture multiplier. No image, map, texture, MTL, shader or external world asset is fetched automatically. For OBJ, explicitly pass a local `--mtl FILE.mtl` to attach `Kd` coefficients and whether `map_Kd` exists. The transfer function is not standardized; these are raw hints, not measured color. No texture path is opened. A JSON glTF may read the explicitly referenced geometry .bin,
relative to the model folder (including subfolders). Remote, absolute, escaped
parent, symlink and non-.bin references are rejected. Use GLB to carry geometry
as a single file. XML entities/DTDs and external XML instance references are
rejected. Raw model+geometry sidecars are capped at 128 MiB, geometry at a
4-million-item safety limit (vertices and faces), and hierarchy depth at 128.
Accessors and instantiated geometry are independently bounded.

Not a general scene importer: no rigged/deformed meshes, morphs, required glTF
extensions (including compressed geometry), GPU instancing, COLLADA 1.5,
COLLADA skew/look-at, mixed COLLADA asset up-axis/units, polygon holes, FBX NURBS
surfaces or geometry caches. Animation is not evaluated, and cameras, lights,
shaders and texture assets are not brought into the result. If the parser
rejects a supported extension, re-export static triangulated geometry as GLB.

## Optional FBX installation

No additional package is needed for OBJ, STL, glTF/GLB or DAE parsing.
For FBX, install the optional adapter into the *same Python environment* as
the toolkit. The distribution is **pyfbx-ufbx**, not the unrelated **pyfbx**
distribution on PyPI. The tested public source revision has no index wheel;
the command intentionally builds a wheel locally using build isolation.
It needs Python 3.10+, Git, CMake 3.20+ (the backend can install CMake),
and C99/C++17 toolchains. Use Python development headers and GCC/G++ on Linux;
on Windows use VS Build Tools with the Desktop development with C++ workload
from a developer prompt. Runtime was verified on Linux CPython 3.12 only.

~~~sh
python -m venv .venv-fbx
. .venv-fbx/bin/activate
CC=gcc CXX=g++ CMAKE_BUILD_PARALLEL_LEVEL=2 python -m pip install \
  'pyfbx-ufbx @ git+https://github.com/Digon-SK/PyFBX.git@463cdccc7a1b7c201b0deac8f99aceeb3ef51982'
~~~

On Windows use the virtual environment's Scripts\python.exe, omit the CC/CXX
assignments and pass the same quoted dependency to pip. The installed adapter
is [PyFBX 0.1.0 (MIT)](https://github.com/Digon-SK/PyFBX/blob/463cdccc7a1b7c201b0deac8f99aceeb3ef51982/LICENSE)
over [ufbx 0.23.0 (MIT or Unlicense)](https://github.com/Digon-SK/PyFBX/blob/463cdccc7a1b7c201b0deac8f99aceeb3ef51982/third_party/ufbx/LICENSE).
Neither the adapter nor its binaries are shipped or installed automatically
by the toolkit. The adapter gets bytes, with external files/cache evaluation
disabled, embedded assets skipped, and native memory/depth limits enabled.
Without it, FBX import fails with the install command and an option to re-export
as GLB.

## Verification fixtures

[Original tiny Blender and Assimp exporter fixtures](../../tests/fixtures/reference-geometry/mesh/README.md)
are checked in. Tests exercise the exporter outputs without needing either
exporter installed:

~~~sh
python -m unittest discover -s tests -p test_refmesh.py -v
~~~

With the optional backend installed in the same venv, the command also verifies
the three FBX exports. To require that FBX actually runs instead of skipping,
set REFMESH_TEST_FBX=1 in the environment. The fixture README includes the
generator scripts, provenance and pinned snapshot hashes. Native reader and
CLI checks are separate; the installed CLI uses the toolkit's existing
geometry extra for measurements.

Format references: [Wavefront Advanced Visualizer Appendix B1](https://paulbourke.net/dataformats/obj/obj_spec.pdf),
[STL binary](https://www.loc.gov/preservation/digital/formats/fdd/fdd000505.shtml)
and [ASCII](https://www.loc.gov/preservation/digital/formats/fdd/fdd000506.shtml)
format archives, [Khronos glTF 2.0 specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html),
[Khronos COLLADA 1.4.1 specification](https://www.khronos.org/files/collada_spec_1_4.pdf)
and [matrix convention](https://wikis.khronos.org/collada/Syntax_rules_for_COLLADA_Extensions),
[ufbx node transforms](https://ufbx.github.io/elements/nodes/).
