"""Replay the post-implementation descriptions independently written by #78."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from run import ROOT, HERE, check_baseline, dumps, pugc, verify_corpus


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-repo",type=Path,required=True)
    parser.add_argument("--pugc",type=Path,help="Use this exact installed executable for the new arm")
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    pinned=args.baseline_repo.resolve()
    check_baseline(pinned,verify_corpus()[0]["baseline"])
    cases=json.loads((HERE/"independent-descriptions.json").read_bytes())
    runs=[]
    with TemporaryDirectory() as tmp:
        for case in cases:
            for lang in ("ru","en"):
                query=["atlas","find",case[lang],"--single"]
                original,_,old_code=pugc(pinned,query,cwd=Path(tmp))
                updated,_,new_code=pugc(ROOT,query,executable=args.pugc,cwd=Path(tmp))
                if old_code or new_code:
                    raise RuntimeError(f"CLI error for supplementary case {case['case_id']}/{lang}")
                ids=lambda result:[r["objectId"] for r in result["data"]["results"]]
                a,b=ids(original),ids(updated)
                runs.append({"id":case["case_id"],"lang":lang,"targets":case["acceptable_ids"],
                             "baseline":a,"production":b})
    summary={}
    for name in ("baseline","production"):
        summary[name]={}
        for k in (1,5):
            summary[name][f"top{k}"]=sum(bool(set(r[name][:k]) & set(r["targets"])) for r in runs)
    args.out.write_text(dumps({"n":len(runs),"runs":runs,"summary":summary}),encoding="utf8")
    print(dumps(summary),end="")


if __name__=="__main__":
    main()
