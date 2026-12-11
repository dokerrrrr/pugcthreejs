"""Source and coordinates for the environment shared by PUGC visualizations."""
from pathlib import Path

from . import cli_protocol as cli
from .resources import ASSET_DIR, file_sha256, user_cache_dir

# The editor URL identifies the original scene in reports. The asset lives here.
SCENE_EDITOR_URL = "https://plzdntkilmeh.github.io/pugc-editor/scene-editor.html"
ISLAND_NAME = "mod_main_level.glb"
LEGACY_ISLAND_CACHE_NAME = "mod_main_level-3bd69a10.glb"
ISLAND_ASSET_REVISION = "2af44de0fbabe8e93cc14dbb8545f2f899ad8c38"
ISLAND_URL = (
    f"https://media.githubusercontent.com/media/dokerrrrr/pugcthreejs/{ISLAND_ASSET_REVISION}/assets/{ISLAND_NAME}"
)
ISLAND_SHA256 = "e72dbad55c8c1499ad899b9e50707a0c657952c60024b94a21043fd15d7540dd"
ISLAND_SIZE = 11_579_416
ISLAND_BOUNDS_M = (0, 0, 1020, 1020)
ISLAND_Z_RANGE_M = (-204.19, 17.31)
WATER_BOUNDS_M = (-5000, -5000, 6020, 6020)
WATER_Z_M = 0.0  # The scene editor's world grid is at Three.js Y = 0, which maps to game Z = 0.
TERRAIN_COLOR = (.54, .47, .34)
ROCK_COLOR = (.46, .44, .4)
WATER_COLOR = (.12, .36, .53)


def add_arguments(parser):
    parser.add_argument("--base-level", type=Path, help="Local copy of the verified island GLB")


def resolve_base_level(args, parser):
    if args.base_level is not None:
        candidates = (args.base_level,)
    else:
        cache = user_cache_dir()
        candidates = (ASSET_DIR / ISLAND_NAME, cache / ISLAND_NAME, cache / LEGACY_ISLAND_CACHE_NAME)
    path = candidates[0].expanduser().resolve()
    try:
        for candidate in candidates:
            resolved = candidate.expanduser().resolve()
            if resolved.is_file() and resolved.stat().st_size == ISLAND_SIZE and file_sha256(resolved) == ISLAND_SHA256:
                return resolved
        if path.is_file():
            from .asset_packs import lfs_pointer

            pointer = lfs_pointer(path)
            if pointer is not None and isinstance(parser, cli.MachineParser):
                raise cli.CliError(cli.RESOURCE, "lfs_pointer", "The island file is a Git LFS pointer.",
                                   pointer.get("lfs_recovery") or "Run git lfs install --local and git lfs pull.",
                                   path=path, field="--base-level")
        raise ValueError("File is missing or its SHA-256 differs from the pinned island GLB")
    except cli.CliError:
        raise
    except (OSError, ValueError) as exc:
        message = f"Cannot load the starting island ({path}): {exc}"
        action = "Pass a verified GLB with --base-level or place mod_main_level.glb in PUGCTHREEJS_ASSET_DIR."
        if isinstance(parser, cli.MachineParser):
            raise cli.CliError(cli.RESOURCE, "base_level_unavailable", message, action,
                               path=path, field="--base-level") from exc
        parser.error(f"{message}. {action}")


def environment_metadata():
    return {
        "scene_editor_url": SCENE_EDITOR_URL,
        "island_url": ISLAND_URL,
        "island_sha256": ISLAND_SHA256,
        "island_bounds_m": ISLAND_BOUNDS_M,
        "island_z_range_m": ISLAND_Z_RANGE_M,
        "water_bounds_m": WATER_BOUNDS_M,
        "water_z_m": WATER_Z_M,
        "water_z_source": "scene_editor_grid",
    }
