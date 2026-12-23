"""Generate original CC0 brush fixtures. Optional compilers are external tools."""

import argparse
from pathlib import Path
import shutil
import struct
import subprocess

WEDGE = """{
( -32 0 0 ) ( -32 64 0 ) ( -32 0 16 ) r_wall 0 0 0 1 1
( 32 0 0 ) ( 32 0 16 ) ( 32 64 0 ) r_wall 0 0 0 1 1
( 0 0 0 ) ( 0 0 16 ) ( 32 0 0 ) r_wall 0 0 0 1 1
( 0 64 0 ) ( 32 64 0 ) ( 0 64 16 ) r_wall 0 0 0 1 1
( 0 0 0 ) ( 32 0 0 ) ( 0 64 0 ) r_floor 0 0 0 1 1
( 0 0 32 ) ( 0 64 64 ) ( 32 0 32 ) r_roof 0 0 0 1 1
}"""
PATCH = """{
patchDef2
{
r_roof
( 3 3 0 0 0 )
(
( ( 64 0 8 0 0 ) ( 80 0 24 0.5 0 ) ( 96 0 8 1 0 ) )
( ( 64 16 8 0 0.5 ) ( 80 16 24 0.5 0.5 ) ( 96 16 8 1 0.5 ) )
( ( 64 32 8 0 1 ) ( 80 32 24 0.5 1 ) ( 96 32 8 1 1 ) )
)
}
}"""
MATERIALS = {"r_wall": 96, "r_floor": 64, "r_roof": 192}


def _wad(path):
    directory, contents = bytearray(), bytearray()
    for name, color in MATERIALS.items():
        label = name.encode("ascii")
        data = struct.pack("<16s6I", label, 16, 16, 40, 296, 360, 376) + bytes([color]) * 340
        directory += struct.pack("<IIIbb2x16s", 12 + len(contents), len(data), len(data), 68, 0, label)
        contents.extend(data)
    path.write_bytes(struct.pack("<4sII", b"WAD2", len(MATERIALS), 12 + len(contents)) + contents + directory)


def generate(output, qbsp=None, q3map=None):
    output.mkdir(parents=True, exist_ok=True)
    classic = '{\n"classname" "worldspawn"\n"wad" "reflevel.wad"\n' + WEDGE + '\n}\n'
    classic += '{\n"classname" "info_player_start"\n"origin" "0 32 100"\n}\n'
    (output / "wedge.map").write_text(classic, encoding="utf-8")
    if qbsp:
        _wad(output / "reflevel.wad")
        subprocess.run(
            [qbsp, "-noclip", "-nofill", "wedge.map", "quake29-wedge.bsp"],
            cwd=output, check=True,
        )
    if q3map:
        base = output / "quake3" / "baseq3"
        maps, scripts, tex = (base / sub for sub in ("maps", "scripts", "textures"))
        for path in [maps, scripts, tex]:
            path.mkdir(parents=True, exist_ok=True)
        (scripts / "shaderlist.txt").write_bytes(b"\n")
        for name, color in MATERIALS.items():
            header = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, 16, 16, 24, 0)
            (tex / (name + ".tga")).write_bytes(header + bytes([color]) * 3 * 256)
        map_file = maps / "wedge-q3.map"
        map_file.write_text(
            '{\n"classname" "worldspawn"\n' + WEDGE + "\n" + PATCH + '\n}\n'
            + '{\n"classname" "info_player_deathmatch"\n"origin" "0 32 100"\n}\n',
            encoding="utf-8",
        )
        subprocess.run(
            [q3map, "-game", "quake3", "-fs_basepath", str(base.parent),
             "-fs_homepath", str(output / "empty-home"), str(map_file)],
            cwd=base, check=True,
        )
        shutil.copyfile(map_file, output / "wedge-q3.map")
        shutil.copyfile(map_file.with_suffix(".bsp"), output / "ibsp46-wedge.bsp")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda p: Path(p).resolve())
    parser.add_argument("--qbsp", type=lambda p: str(Path(p).resolve()))
    parser.add_argument("--q3map", type=lambda p: str(Path(p).resolve()), help="Path to NetRadiant q3map2")
    args = parser.parse_args()
    generate(args.output, args.qbsp, args.q3map)

