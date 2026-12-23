"""Build the small reproducible native handoff, never embedding source or stock assets."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "docs/appearance"
CASES = {
    "D": ("Herring-Court", "Herring-Court.recipe.json", 140, "Открытый рынок и галерея"),
    "E": ("Tide-Loom", "Tide-Loom.recipe.json", 155, "Выставочный павильон с настилом"),
    "F": ("Sketch-Exchange", "recipe.json", 30, "Павильон из штатных деталей"),
}
def cli(*arguments):
    response=json.loads(subprocess.check_output([sys.executable,"-B","-m","pugc_toolkit","--json",*map(str,arguments)],cwd=ROOT))
    if response["exit_code"] != 0: raise ValueError(response["diagnostics"])
    return response["data"]
def main():
    entries={}; maps={}
    for key,(name,recipe,limit,title) in CASES.items():
        folder=RELEASE/"deliveries"/key
        src=folder/(name+".pugc")
        ident=cli("release-status",src)
        val=cli("validate",src,"--expect-pair-sha256",ident["pair_sha256"])
        if not val["valid"] or val["devices"] or val["deviceEvents"] or val["objects"]>limit:
            raise ValueError(f"not a valid static release: {key}")
        vals=[src.name,src.name+".json","base.json",recipe]
        for n in vals: entries[key+"/"+n]=(folder/n).read_bytes()
        maps[key]={"label_ru":title,"map":vals[0],"sidecar":vals[1],"base":vals[2],"recipe":vals[3],
                   "placed_objects":val["objects"],"budget":limit,"map_sha256":ident["pugc_sha256"],
                   "sidecar_sha256":ident["receipt_sha256"],"pair_sha256":ident["pair_sha256"],
                   "pubg_client_status":ident["client_status"],
                   "recipe_checks":len(json.loads(entries[key+"/"+recipe]).get("checks",[]))}
    m=(json.dumps({"schema":1,"maps":maps},ensure_ascii=False,indent=2)+"\n").encode()
    (RELEASE/"deliveries/MAPS.json").write_bytes(m);entries["MAPS.json"]=m
    entries["README.ru.txt"]=("""В каждой папке .pugc и соседний .pugc.json — готовая пара. Не разъединяйте их.
В PUBG PC эти проекты не проверялись. Внутри нет исходных референсов или текстур.
Для программной проверки установите опубликованный wheel с [geometry], укажите каталог своих
штатных архивов в PUGCTHREEJS_ASSET_DIR; методика и результаты: docs/appearance в той же ветке.
Проверка: pugc --json release-status <map.pugc>. Сборка заново (новая папка вывода):
pugc --json compose <base.json> <recipe из MAPS.json> --meshes <ugc_meshes_all.zip> --out <новая папка>/<map.pugc>
Сверяйте SHA-256 и обоих файлов, и пары (MAPS.json). Для острова и кадров требуются отдельные штатные ассеты.
""").encode("utf8")
    dest=RELEASE/"downloads"/"Appearance-Remakes.zip";dest.parent.mkdir(exist_ok=True,parents=True)
    with ZipFile(dest,"w") as z:
        for key,data in sorted(entries.items()):
            i=ZipInfo(key,(2026,12,22,0,0,0));i.compress_type=ZIP_DEFLATED;i.external_attr=0o100644<<16;i.create_system=3
            z.writestr(i,data)
    with ZipFile(dest) as z:
        assert z.testzip() is None and {x:z.read(x) for x in z.namelist()}==entries
    print(f"{dest.name}: {len(entries)} members; {dest.stat().st_size} bytes; {sha256(dest.read_bytes()).hexdigest()}")
if __name__=="__main__": main()
