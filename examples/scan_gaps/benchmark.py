"""Deterministic, labelled triangle-scene stress test. No PUGC input or stock pack is needed.
Run from the repository: PYTHONPATH=. python examples/scan_gaps/benchmark.py --seed 23301
The scanner receives ordinary triangles, a route profile and pre-existing ideal bodies, not labels.
"""

import argparse
import hashlib
import json
import time

import numpy as np

from pugc_toolkit.gap_intent import Closure
from pugc_toolkit.gap_play_area import PlayArea
from pugc_toolkit.gap_scan import Part, scan

B = np.array([[i & 1, (i >> 1) & 1, (i >> 2) & 1] for i in range(8)])
F = np.array(
    [
        [0, 1, 3],
        [0, 3, 2],
        [4, 5, 7],
        [4, 7, 6],
        [0, 1, 5],
        [0, 5, 4],
        [2, 3, 7],
        [2, 7, 6],
        [0, 2, 6],
        [0, 6, 4],
        [1, 3, 7],
        [1, 7, 5],
    ]
)


def measure(seed=23301, remote=3000):
    rng = np.random.default_rng(seed)
    rooms = 36
    positive = set()
    parts = []
    solids = []
    primary = []
    routes = []
    labels = {}
    classes = ["missing skin"] * 3 + [
        "designed narrow inlet",
        "designed portal",
        "good contact",
        "hidden crack",
        "detail only",
        "off-route",
    ]
    work = rng.permutation(classes * 4).tolist()
    # All ordinary rooms are on one height band, while the unplayable layer is stacked above.
    for k, kind in enumerate(work):
        x, y = k % 6 * 1200, k // 6 * 1200
        z = 1050 if kind == "off-route" else 0
        t = np.radians(rng.uniform(-175, 175))
        rot = np.array(
            [[np.cos(t), np.sin(t), 0], [-np.sin(t), np.cos(t), 0], [0, 0, 1]]
        )
        origin = np.array([x, y, z])
        width = float(rng.uniform(2.01, 25.5))
        if kind == "good contact":
            width = 0.0
        if kind == "designed portal":
            width = float(rng.uniform(83.0, 115.0))
        start = len(parts)

        def box(name, lo, hi, *, ideal=None, struct=False):
            n = len(parts)
            lo = np.array(lo, float)
            hi = np.array(hi, float)
            vertices = (lo + B * (hi - lo)) @ rot + origin
            parts.append(Part(n, name, 16200, vertices[F], rot.copy(), True))
            if struct:
                primary.append(n)
                L, H = (lo, hi) if ideal is None else map(np.array, ideal)
                solids.append(
                    dict(
                        index=n,
                        center_cm=(((L + H) / 2) @ rot + origin).tolist(),
                        half_cm=((H - L) / 2).tolist(),
                        axes=rot.tolist(),
                    )
                )

        nominal = width / 2
        # Author's construction bodies. In some rooms both the approved plan and the
        # realized meshes intentionally contain a narrow slit, visually indistinguishable from a fault.
        planned_join = kind in ("missing skin", "hidden crack", "off-route")
        box(
            "a",
            [-180, -9, 0],
            [0, 9, 270],
            ideal=([-180, -9, 0], [nominal, 9, 270]) if planned_join else None,
            struct=kind != "detail only",
        )
        box(
            "b",
            [width, -9, 0],
            [185, 9, 270],
            ideal=([nominal, -9, 0], [185, 9, 270]) if planned_join else None,
            struct=kind != "detail only",
        )
        box("floor", [-350, -440, -15], [350, 320, 0], struct=True)
        if kind == "hidden crack":
            box("opaque complete back plate", [-195, 13, 0], [197, 18, 270])
        if kind != "off-route":
            routes.append(
                dict(
                    name=f"route-{k}",
                    feet_cm=(
                        (np.array([[0, -340, 0], [0, -96, 0]]) @ rot) + origin
                    ).tolist(),
                )
            )
        labels[(start, start + 1)] = kind
        if kind == "missing skin":
            positive.add((start, start + 1))
    for j in range(remote):
        k = len(parts)
        p = np.array([30000 + (j % 100) * 1100, 30000 + (j // 100) * 900, 0])
        v = p + B * [210.0, 40.0, 300.0]
        parts.append(Part(k, "unplayable skyline", 16200, v[F], np.eye(3), True))
    profile = PlayArea(
        dict(
            schema="pugc-play-area/1",
            units="game-xyz-cm",
            volumes=[
                dict(
                    name="playable rooms only",
                    xy_cm=[[-550, -550], [6550, -550], [6550, 6550], [-550, 6550]],
                    z_cm=[-45, 450],
                )
            ],
            routes=routes,
        )
    )
    profile.map_hash = "a" * 64  # Synthetic pinned fixture, never used on real PUGCs.
    i = Closure(dict(primary_indices=primary, nominal_solids=solids), profile)
    t0 = time.perf_counter()
    stats = {}
    result = scan(
        parts,
        minimum=1.0,
        maximum=30.0,
        min_run=45.0,
        step=6.0,
        area=profile,
        stats=stats,
        strict_intent=i,
    )
    accepted, _, _ = i.accepted(result)
    elapsed = time.perf_counter() - t0
    found = {tuple(f["indices"]) for f in accepted}
    fp = sorted(found - positive)
    fn = sorted(positive - found)
    tp = len(found & positive)
    return dict(
        seed=seed,
        instances=len(parts),
        triangles=len(parts) * 12,
        off_zone_background=remote,
        rooms=rooms,
        expected=len(positive),
        categories={k: work.count(k) for k in sorted(set(work))},
        tp=tp,
        fp=len(fp),
        fn=len(fn),
        precision=tp / max(1, len(found)),
        recall=tp / len(positive),
        false_positives=[(p, labels.get(tuple(p))) for p in fp],
        false_negatives=fn,
        elapsed_seconds=round(elapsed, 3),
        stats=stats,
        result_sha256=hashlib.sha256(
            json.dumps(accepted, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=23301)
    p.add_argument("--remote", type=int, default=3000)
    args = p.parse_args()
    if args.remote < 0 or args.remote > 10000:
        p.error("Choose 0..10000 background instances")
    r = measure(args.seed, args.remote)
    print(json.dumps(r, indent=2))
    raise SystemExit(2 if r["fp"] or r["fn"] else 0)
