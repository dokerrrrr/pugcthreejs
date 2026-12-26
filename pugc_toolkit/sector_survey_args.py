"""CLI declarations: no optional geometry dependencies at import time."""
from pathlib import Path


def add_arguments(parser):
    parser.add_argument("reference", type=Path, help="Canonical imported reference IR (.json or .json.gz).")
    parser.add_argument("--nav", type=Path, help="Explicit local CS:GO NAV 16/subversion 1 in the IR's source coordinate system.")
    parser.add_argument("--walkable-part", action="append", default=[], metavar="IR_ID",
                        help="Explicitly mark every triangle of this exact IR part as walkable; repeat.")
    parser.add_argument("--walkable-selection", type=Path,
                        help='Explicit walkable face references: {"selections":[{"part":"r00001","faces":[0,1]}]}.')
    parser.add_argument("--region", required=True, type=float, nargs=6,
                        metavar=("MIN_X", "MIN_Y", "MIN_Z", "MAX_X", "MAX_Y", "MAX_Z"),
                        help="Named focus region in game XYZ centimeters; never clips whole-map navigation.")
    parser.add_argument("--region-id", default="focus", help="Explicit focus-cell ID (default focus).")
    parser.add_argument("--landmarks", type=Path,
                        help="Optional JSON array or {landmarks:[...]} of explicitly measured game-cm proxy boxes with evidence.")
    parser.add_argument("--out", type=Path, required=True, help="New JSON survey file. Existing files are never replaced.")
