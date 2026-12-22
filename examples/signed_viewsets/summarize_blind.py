"""Compute descriptive differences from the released, decoded two-reviewer scores."""
import argparse
import json
from pathlib import Path


def summarize(result):
    if result["schema"] != "pugc-blind-ratings/1":
        raise ValueError("Unrecognized report schema.")
    metadata = result["reviewers"]
    if len(metadata) != 2 or len(result["criteria"]) != 3:
        raise ValueError("Expected two reviewers and the three fixed criteria.")
    conditions = {"first", "second"}
    comparisons, reviewers, case_ids = {}, {}, set()
    missing = 0

    def differences(a, b, *, absolute=True):
        return [None if x is None or y is None else abs(x - y) if absolute else x - y
                for x, y in zip(a, b, strict=True)]

    for reviewer, record in metadata.items():
        originals, repeats = {}, {}
        for row in record["cases_in_review_order"]:
            condition, scores, label = row["condition"], row["scores"], row["case"]
            if (condition not in conditions or label in case_ids or type(row["hidden_repeat"]) is not bool
                    or len(scores) != 3 or any(s is not None and (type(s) is not int or not 1 <= s <= 5) for s in scores)):
                raise ValueError(f"Invalid score row for reviewer {reviewer}.")
            case_ids.add(label)
            missing += sum(s is None for s in scores)
            pairs = repeats if row["hidden_repeat"] else originals
            if condition in pairs:
                raise ValueError(f"Duplicate original/repeat row for reviewer {reviewer}.")
            pairs[condition] = scores
        if originals.keys() != conditions or len(repeats) != 1:
            raise ValueError(f"Reviewer {reviewer} needs two originals and one hidden repeat.")
        repeat, = repeats.keys()
        comparisons[reviewer] = {"preference": record["preference"],
                                 "second_minus_first": differences(originals["second"], originals["first"], absolute=False),
                                 "hidden_repeat_condition": repeat,
                                 "absolute_repeat_drift": differences(repeats[repeat], originals[repeat])}
        reviewers[reviewer] = originals
    if {r["hidden_repeat_condition"] for r in comparisons.values()} != conditions:
        raise ValueError("The hidden repeat must contrast conditions across the two reviewers.")
    a, b = reviewers.values()
    return {"criteria": result["criteria"], "per_reviewer": comparisons,
            "absolute_between_reviewer_difference": {k: differences(a[k], b[k]) for k in sorted(conditions)},
            "missing_scores": missing, "unavailable_scoring_views": result["unavailable_scoring_views"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ratings", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(json.loads(args.ratings.read_bytes())), indent=2))
