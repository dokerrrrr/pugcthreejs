"""Register arguments without importing optional geometry packages."""
def add_parser(actions):
    from pathlib import Path
    p=actions.add_parser("sector-refine",help="Re-rank retained interior records against measured player-eye, wall and floor samples without borrowing slots or changing seams.")
    p.add_argument("plan",type=Path);p.add_argument("reference",type=Path);p.add_argument("survey",type=Path)
    p.add_argument("--base-reference",type=Path,help="Original undetailed reference for an older plan lacking source registration.")
    p.add_argument("--eyes",type=int,default=48,help="8..96 actual playable positions; default 48.")
    p.add_argument("--continuous-surfaces",action="store_true",help="Opt-in: propose large rotated panels strictly inside same-material measured surfaces, maintaining the existing sector quota and seam IDs.")
    p.add_argument("--solid-backings",action="store_true",help="Opt-in: test closed convex input mesh parts as solid stock backings instead of loose visible plates.")
    p.add_argument("--solid-source",type=Path,help="Optional exact original Source 1 BSP21 for world-solid halfspaces, with --solid-backings and --continuous-surfaces.")
    p.add_argument("--structural-spans",action="store_true",help="Offer a continuous backing inside actual projected shallow relief, maintaining measured openings. Separate exact from approximate cover.")
    p.add_argument("--out",type=Path,required=True)
