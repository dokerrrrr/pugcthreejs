"""Pair default and classic atlas CLI timings, excluding unrelated model work."""
import argparse
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from run import ROOT, command_for, dumps, expand, pugc, verify_corpus


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--pugc",type=Path,help="Use this exact installed pugc for both modes")
    a=p.parse_args()
    case_data,_=verify_corpus()
    entries={c["key"]:c for c in expand(case_data)}
    keys=("n01/ru","n02/en","n03/ru","n05/en","n06/ru","n07/en","n08/ru","n09/en")
    rows={"classic":[],"default":[]}
    with TemporaryDirectory() as tmp:
        for idx,key in enumerate(keys):
            cmd=command_for(entries[key],None)
            for engine in (("classic","default") if idx%2==0 else ("default","classic")):
                _,ms,status=pugc(ROOT,[*cmd,"--atlas-engine",engine],executable=a.pugc,cwd=Path(tmp))
                if status:
                    raise RuntimeError(f"CLI returned {status} in {engine} for {key}")
                rows[engine].append({"key":key,"milliseconds":round(ms,3)})
    data={"paired_fresh_cli_same_machine":rows,
          "median_ms":{k:round(median(x["milliseconds"] for x in v),2) for k,v in rows.items()},
          "per_query_overhead_median_ms":round(median(b["milliseconds"]-a["milliseconds"]
                                                      for a,b in zip(rows["classic"],rows["default"],strict=True)),2)}
    a.out.write_text(dumps(data),encoding="utf8")
    print(dumps(data),end="")


if __name__=="__main__":
    main()
