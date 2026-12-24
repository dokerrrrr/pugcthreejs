"""Register arguments without importing optional geometry packages."""
def add_parser(actions):
    from pathlib import Path
    p=actions.add_parser("sector-refine",help="Re-rank retained interior records against measured player-eye, wall and floor samples without borrowing slots or changing seams.")
    p.add_argument("plan",type=Path);p.add_argument("reference",type=Path);p.add_argument("survey",type=Path)
    p.add_argument("--base-reference",type=Path,help="Original undetailed reference for an older plan lacking source registration.")
    p.add_argument("--eyes",type=int,default=48,help="8..96 actual playable positions; default 48.")
    p.add_argument("--continuous-surfaces",action="store_true",help="Opt-in: propose large rotated panels strictly inside same-material measured surfaces, maintaining the existing sector quota and seam IDs.")
    p.add_argument("--out",type=Path,required=True)
