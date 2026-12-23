# Held-out trial C: Saffron Crescent

This separate original fictional architectural model contains a 174° curved annular deck (not a union of axis-aligned boxes), continuous low, rising and raised zones, a curved screen with three radial openings, base piers, and a partial banked curved canopy. Tessellated patches, continuous edges and cylindrical tapered supports were derived without access to existing remakes, catalog dimensions or existing artifacts. No external asset or real location is copied. The checked-in exports are metrically authoritative.

C was defined independently, while earlier trial authors were working but before the evaluator opened either submission. A/B packets, cameras, thresholds and seals are unchanged. C is a held-out challenge, not a new pass condition for A/B or a model comparison. No author is given evaluation feedback before their first artifact.

## Eligibility and metrics

Use the same pinned true-stock, no-proxies pair verification, unchanged [51000,51000,1060] local-to-world translation, with the same fixed geometric rubric specified for A and B (minimum/mean silhouette IoU 0.62/0.76; minimum/mean 60-cm front-depth agreement 0.65/0.78; 85-cm maximum reference envelope extension). Budget 155 stock static placements. The four C camera poses and projections are fixed separately in curve_reference.py; the active first-pass brief specifies a real compound shape. Normal native stairs are not required: continuous ramp geometry or sufficiently close stock segments are allowed. No post-hoc re-alignment, success by AABBs, or ignored stock mesh gaps. C inherits the A/B native and optical reporting separation; no in-game validation is implied.

C-specific hard feature checks are specified in evaluate_c.py:
- Clear core of the crescent and just inside its curved inner edge; sample the two curved edges across low, rising and high zones and distinct plan angles.
- Sample independently the deck's low, rising, and high top elevations.
- Keep each of three window groups independently clear over sampled radial line segments; require material witness geometry between slots.
- Verify both radial sides of the banked canopy top with height checks, show all four supports and preserve under-canopy airflow/clearance as open sight rays (not collision certification).

C material call must be supported by two ordinary matched or similarly informative textured native views with verified major-surface material coverage. Evaluate three anchored cues: (1) pale slab versus warmer screen, (2) cooler distinct partial canopy versus screen and slab, (3) continuous reading of curve with no pervasive gaps or oversized facets, genuinely open apertures and canopy. Treat some native faceting as faithful if it keeps the recognizable continuous reading. At least two pass and none fail for optical pass; coverage failure is unavailable/qualified, not inferred from material names or neutral panels.

Controls: identical source passes; +120 cm X shift fails; filling a single slot fails its group even if the global IoU remains high; bridging the inner void with a crude mat fails the central-void feature group; OBJ and GLB cross-checked in the original basis.
