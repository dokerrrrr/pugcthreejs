from ctypes import CDLL, c_char_p, c_uint, c_void_p
from ctypes.util import find_library
from pathlib import Path
import os

out = Path(os.environ["REFMESH_EXPORT_ROOT"])
name = find_library("assimp")
if not name:
    raise RuntimeError("Install the libassimp system library to regenerate the fixtures.")
lib = CDLL(name)
lib.aiImportFileFromMemory.argtypes = c_char_p, c_uint, c_uint, c_char_p
lib.aiImportFileFromMemory.restype = c_void_p
lib.aiExportScene.argtypes = c_void_p, c_char_p, c_char_p, c_uint
lib.aiReleaseImport.argtypes = (c_void_p,)
lib.aiReleaseImport.restype = None
data = (out / "panel.glb").read_bytes()
scene = lib.aiImportFileFromMemory(data, len(data), 0, b"glb")
if not scene:
    raise RuntimeError("Assimp GLB import failed")
try:
    for fmt, name in ((b"collada", "panel.dae"), (b"fbxa", "panel-ascii.fbx")):
        if lib.aiExportScene(scene, fmt, os.fsencode(out / name), 0):
            raise RuntimeError(f"Assimp {name} export failed")
finally:
    lib.aiReleaseImport(scene)
