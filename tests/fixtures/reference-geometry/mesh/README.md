# Original static mesh fixture: an asymmetric pair of panels

The original synthetic panel is four local vertices forming two triangles.
One copy is parented and scaled; the other is mirrored. Each triangle uses
a different material. Geometry and material names are authored by this
project; these contain no third-party model, images, user data or game assets.
The generator and its output may be used under the repository license.

- [generate_blender.py](generate_blender.py): Blender 4.3.2 generated OBJ/MTL,
  little-endian and ASCII STL, separated glTF and GLB, and binary FBX 7.4
  in Y-up and Z-up variants. The OBJ MTL is included to preserve the complete
  export; the importer intentionally never opens it.
- [generate_assimp.py](generate_assimp.py): libassimp.so.5.4.3 read the Blender
  GLB and generated the COLLADA 1.4.1 and ASCII FBX 7.5. The ASCII exporter
  identifies itself as Assimp 5.4.0. It records centimetres but leaves the
  glTF-origin coordinate numbers unchanged, so after reading file metadata
  its model is exactly 100 times smaller than the binary Blender fixture.
- [SHA256SUMS](SHA256SUMS) pins the exact committed bytes. Exporters can change
  timestamps, headers or node order on regeneration; verify geometric
  invariants rather than expecting byte-identical regenerated files.

The tests use this snapshot by default, without Blender or Assimp installed.
Run from the repository root:

~~~sh
python -m unittest discover -s tests -p test_refmesh.py -v
~~~

The FBX test runs with the [optional adapter](../../../../docs/reference-geometry/mesh-formats.md#optional-fbx-installation)
installed. Set REFMESH_TEST_FBX=1 to make it fail instead of skip if the dependency
is unavailable. To verify freshly generated data with the exporters installed
on Linux:

~~~sh
export REFMESH_EXPORT_ROOT="$(mktemp -d)"
blender -b -t 1 --factory-startup --python-exit-code 21 \
  --python tests/fixtures/reference-geometry/mesh/generate_blender.py
python tests/fixtures/reference-geometry/mesh/generate_assimp.py
REFMESH_TEST_FBX=1 python -m unittest discover -s tests -p test_refmesh.py -v
~~~
