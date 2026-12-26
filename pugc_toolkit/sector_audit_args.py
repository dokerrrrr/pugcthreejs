"""Argument declarations without loading optional geometry dependencies."""
from pathlib import Path
from .resources import MESHES
from .pair_identity import add_expected_pair_argument


def add_arguments(parser):
    parser.add_argument("reference", type=Path, help="Imported .reference.json or .reference.json.gz.")
    parser.add_argument("pugc", type=Path, help="Saved native map with its .pugc.json companion.")
    parser.add_argument("--meshes", type=Path, default=MESHES, help="Complete local native mesh ZIP.")
    parser.add_argument("--spec", type=Path, help="JSON sector, cameras, bands, protected probes and optional thresholds.")
    parser.add_argument("--region", type=float, nargs=6, metavar=("MIN_X", "MIN_Y", "MIN_Z", "MAX_X", "MAX_Y", "MAX_Z"))
    parser.add_argument("--space", choices=("game", "source"), help="Units of --region. Other spec coordinates are game cm.")
    parser.add_argument("--step-cm", type=float, help="Maximum grid pitch; default 48 cm, with two deterministic phases.")
    parser.add_argument("--tolerance-cm", type=float, help="Surface/first-hit tolerance; default 26 cm.")
    parser.add_argument("--backing-cm", type=float, help="Same-placement opposite backing allowance; 0 disables it.")
    parser.add_argument("--band", action="append", nargs=3, metavar=("ID", "MIN_GAME_Z", "MAX_GAME_Z"))
    parser.add_argument("--sheet", type=Path, help="Optional side-by-side false-color perspective and residual PNG; requires cameras.")
    parser.add_argument("--out", type=Path, help="Optional full report JSON.")
    add_expected_pair_argument(parser)

