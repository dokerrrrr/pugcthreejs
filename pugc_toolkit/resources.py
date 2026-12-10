"""Filesystem locations shared by the wheel and the source checkout."""
from functools import lru_cache
from hashlib import file_digest
import os
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
ROOT = PACKAGE_ROOT if (PACKAGE_ROOT / "catalog").is_dir() else PACKAGE_ROOT.parent
CATALOG = ROOT / "catalog"
ASSET_DIR = Path(os.getenv("PUGCTHREEJS_ASSET_DIR") or os.getenv("PUGC_ASSET_DIR") or ROOT / "assets").expanduser().resolve()
MESHES = ASSET_DIR / "ugc_meshes_all.zip"
TEXTURES = ASSET_DIR / "PUGC_Textures_Ready.zip"
PROFILE = CATALOG / "placement_profile.json"
TEMPLATE = CATALOG / "pugc_v3_empty.json"


def user_cache_dir():
    return Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache").expanduser() / "pugcthreejs"


@lru_cache(maxsize=32)
def _file_digest(path, signature):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def file_sha256(path):
    path = Path(path).resolve()
    stat = path.stat()
    return _file_digest(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


def load_placement_geometry(meshes, base_level):
    try:
        from .placement_geometry import PlacementGeometry
    except ModuleNotFoundError as exc:
        if exc.name not in {"numpy", "PIL"}:
            raise
        from . import cli_protocol as cli

        raise cli.CliError(cli.RESOURCE, "geometry_dependencies_missing", str(exc),
                           "Install the toolkit with the [geometry] extra.") from exc
    return PlacementGeometry(meshes or MESHES, base_level)
