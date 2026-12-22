"""Prepare two isolated anonymous visual-assessment packets; do not score them."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from secrets import randbits
import subprocess
from uuid import UUID

from PIL import Image

SLOTS = ("plan", "axon", "eye")
RUBRIC = """Review cases in review_order.txt, one case at a time. Do not compare metadata, paths, or file hashes.
Judge only these images; do not guess which map came first. For each case independently rate 1–5:
- Readability: can you distinguish the foreground, paths and main placed elements at these angles?
- Composition: how coherent are grouping, spacing and focal balance across the three views?
- Visual finish: how consistent do edges, surface appearance and lighting look?
Use N/A for an unavailable criterion and cite one concrete visible feature and its view slot.
Do not infer mesh bounds, walkability, client collision or game performance.
1 = major problems, 3 = adequate with visible issues, 5 = consistently strong.
Submit each rating before opening the next case. Do not ask the other assessor what they saw.
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", type=Path, required=True)
    parser.add_argument("--first", type=Path, required=True, help="Original viewset.json")
    parser.add_argument("--second", type=Path, required=True, help="Matched viewset.json")
    parser.add_argument("--out", type=Path, required=True, help="New directory for separate assessor packets")
    parser.add_argument("--key", type=Path, required=True, help="New researcher-only JSON outside --out")
    parser.add_argument("--seed", type=int, help="Private seed to reproduce the anonymization")
    args = parser.parse_args()
    out, key = args.out.resolve(), args.key.resolve()
    if out.exists() or key.exists() or key == out or out in key.parents:
        raise ValueError("Use a new packet directory and separate new key path.")
    a, b = args.first.resolve(), args.second.resolve()
    subprocess.run([str(args.pugc.resolve()), "--json", "viewset-check", str(a), "--other", str(b)],
                   check=True, capture_output=True, timeout=60)
    seed = randbits(64) if args.seed is None else args.seed
    rng = Random(seed)
    maps = {label: path for label, path in (("first", a), ("second", b))}
    out.mkdir(mode=0o700)
    researcher = {"seed": seed, "viewset_sha256": {k: sha256(v.read_bytes()).hexdigest() for k, v in maps.items()},
                  "assessments_conducted": 0, "reviewers": {}}
    for n, repeated in enumerate(("first", "second"), 1):
        packet = out / f"assessor-{n}"
        packet.mkdir()
        items = [("first", False), ("second", False), (repeated, True)]
        rng.shuffle(items)
        ids, answers = [], {}
        for condition, hidden in items:
            label = str(UUID(int=rng.getrandbits(128))).split("-")[0]
            if label in answers:
                raise ValueError("Anonymized case name collided; use another seed.")
            case = packet / label
            case.mkdir()
            for slot in SLOTS:
                with Image.open(maps[condition].with_name(f"{slot}.png")) as original:
                    # New pixel-only copy: no PUGC marker, provenance text, original path or hash.
                    pixels = Image.frombytes("RGB", original.size, original.convert("RGB").tobytes())
                    pixels.save(case / f"{slot}.png", compress_level=4 + rng.randrange(4))
            ids.append(label)
            answers[label] = {"condition": condition, "hidden_repeat": hidden}
        (packet / "rubric.txt").write_text(RUBRIC, encoding="utf-8")
        (packet / "review_order.txt").write_text("\n".join(ids) + "\n", encoding="utf-8")
        researcher["reviewers"][f"assessor-{n}"] = answers
    with key.open("x", encoding="utf-8") as stream:
        key.chmod(0o600)
        json.dump(researcher, stream, indent=2)
        stream.write("\n")
    print("Two independent-evaluator packets prepared. No scores were collected.")


if __name__ == "__main__":
    main()
