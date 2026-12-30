"""Deterministic bilingual atlas retrieval. No weights, network or map writes."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
from math import log, sqrt
import re

from . import prop_atlas as native

# Aliases are shared observable concepts, not templates, query-specific
# responses, expected IDs, or instructions to place anything. A * is an
# inflectable prefix; bare words are matched exactly.
CONCEPTS = {
    "stairs": "stairs stair staircase steps treads ступен* лестниц* марш лестнич*",
    "spiral": "spiral helical winding corkscrew винтов* спирал* закруч*",
    "pillar": "post pillar column spindle pole столб* стойк* колонн*",
    "banister": "railing handrail banister rails перил* огражден*",
    "slats": "slat slats plank planks laths рейк* досок доски планк*",
    "gridded": "mesh lattice grid cage wire welded габи* решет* сетк* клетк* проволок*",
    "liquid": "tank container liquid tote ibc barrel drum cistern vessel бак баком емкост* резервуар* жидкост* цистерн*",
    "gas": "gas propane cylinder pressure баллон* газ газов* пропан*",
    "cap": "lid cap filler крышк* пробк* горл*",
    "crate": "crate crates cask chest box ящик* коробк* сундук*",
    "play": "game arcade coinop console gaming ретро* игр* игров* автомат*",
    "monitor": "screen television monitor display экран* диспле* монитор*",
    "controls": "button buttons control controls switches кнопк* клавиш* переключ*",
    "road": "highway traffic road directional roadway дорожн* дорог* шосс*",
    "turn": "chevrons chevron arrows arrow bend turning turn поворот* поворачив* стрелк* шеврон* направлен*",
    "sign": "sign signboard board billboard panel plaque табличк* указател* знак знак* щит щит* вывеск*",
    "timber": "timber wooden wood lumber древесин* деревян* деревом",
    "cladding": "cladding ribbed corrugated rib corrugation профлист* обшивк* гофр* ребрист* рифлен*",
    "cargo": "freight cargo freightliner shipping maritime ocean marine container перевоз* груз* контейнер* морск*",
    "steel": "iron metal metallic steel alloy galvanized металл* сталь* сталь желез* оцинк*",
    "straw": "hay straw grass grassland harvested haystack bale drygrass сен* солом* трав* стог* тюк*",
    "roll": "roll rolled wound rolledup cylindrical cylinder round рулон* скатан* цилиндр* круг* кругл*",
    "lantern": "lamp lighting lantern luminaire light fixture светильник* фонар* ламп* плафон* абажур*",
    "office": "desk desktop reading banker bankers table настоль* стол* банкир* читальн*",
    "rust": "rust rusted rusty oxidized ржав* корроз*",
    "arched": "arch arched curved crook свод* арк* дуг* изогнут*",
    "horizontal": "horizontal flat sideways lying лежащ* лежит горизонтал* низк* плоск*",
    "tread": "rubber rubbery tread tyre tire tires wheel wheels резин* покрыш* протектор* шин* колес*",
    "cluster": "heap cluster bunch pile stack overlapping grouped group груда* груд* стопк* штабел* куч* набор* групп* связк*",
    "ring": "ring collar hoop circular ovoid oval rim кольц* обод* овал* шайб*",
    "hollow": "opening hollow empty perforated through aperture проем* отверсти* пуст* сквоз* просвет*",
    "cover": "roof canopy tent shelter hood cover навес* крыша крыши крышу кровл* козыр* укрыт* тент*",
    "sit": "bench seat sitting park chair скам* лавк* сиден* стул* кресл*",
    "pallet": "pallet loading skid palletized палет* паллет* поддон*",
    "cone": "cone conical pylon marker bollard конус* пирамид* столбик* маркер*",
    "open": "open opened exposed откры*",
    "closed": "closed shut enclosed sealed закры* глух* гермет*",
    "door": "door doors gate hatch shutter ворот* двер* створк* люк*",
    "glass": "glass glaze transparent стекл* прозрач*",
    "concrete": "cement cementitious concrete бетон* цемент*",
    "brick": "brick masonry mortar reddish кирпич* кладк* шов швами",
    "shallow": "thin shallow wafer slim narrow low тонк* мелк* неглуб* узк*",
    "hull": "hull vehicle car truck cab vehicle кузов* автомобил* машин* грузовик* кабин*",
    "height": "high tall height upright vertical verticality высок* верхн* вертикал*",
    "bases": "feet foot base footing legs plinth support ножк* опор* подставк* основан* цокол*",
    "board": "board deck decking plate sheet slabs floor настил* плит* лист листы пластин*",
    "house": "house home building residence cottage house жил* дом домик* здани*",
    "plant": "plant leaves vines tree stem vegetation листьев растен* дерев* крона*",
    "boulder": "boulder rock stone cobble камен* камн* валун* скал*",
    "containerize": "tank canister barrel drum metalbarrel бочка бочк* канистр*",
    "old": "old worn retro weathered vintage стар* потер* изнош*",
}
COLORS = {
    "blue": ("blue azure navy cyan синий синяя синее синюю голуб*", (65, 109, 163)),
    "red": ("red crimson maroon redlike красн* бордов*", (161, 65, 53)),
    "white": ("white pale whiteish cream бел* светл* бледн*", (214, 213, 205)),
    "dark": ("dark black shaded черн* темн*", (53, 53, 52)),
    "green": ("green lime olive зелен* оливк*", (78, 110, 63)),
    "gray": ("gray grey greyish grayish сер* сед*", (133, 133, 133)),
    "brown": ("brown russet chestnut dullbrown коричн* рыжеват*", (120, 83, 55)),
    "orange": ("orange amber orangish оранж* янтар*", (187, 108, 45)),
    "yellow": ("yellow golden gold желт* золот*", (185, 156, 66)),
}
STOP = set("""
a an as at and are for up with below that the to by this those on which is one some used of in or like
it its flat not no without should just if has have from can been would must right very enough small large
tapered common type different any whole piece fixture somewhere all around through only kind what
и а но да в за на под из у к по с со при для ему ее я не ни это та тот том той же или без есть
нужен нужна нужно именно там такой такую такой похожая похожую просто как словно также от над собой
так той брать взять бы вне должен должна должно сильно хорошо собой хочу надо важен важны один одна
""".split())
# Feature and material words alone do not constitute evidence of an object
# identity. This prevents a random green prop for an absent green item.
WEAK = set("""
office horizontal height old open closed shallow bases steel timber glass concrete brick rust cladding
monitor controls panel dark light gray green red white black yellow board ring turn slats door
""".split())
TOKEN = re.compile(r"[^\W\d_]+",re.UNICODE)
NEGATE = {"not","no","without","не","без","никаких","кроме"}
CONTRAST = {"but","however","with","and","а","но","зато","со","с","и"}
RU_END = re.compile(r"(иям|иями|ях|яха|овых|овой|ого|ему|ами|ями|ую|ая|ые|ий|ой|ых|их|ом|ем|ов|ев|ую|ла|ли|ка|ы|а|я|е|у|и|ь)$")


def words(text):
    return TOKEN.findall(text.casefold().replace("ё","е").replace("coin-op","coinop"))


@lru_cache(maxsize=8192)
def stem(t):
    if len(t) >= 5 and any("а" <= x <= "я" for x in t):
        a = RU_END.sub("",t)
        return a if len(a) >= 4 else t
    if t.endswith("ies") and len(t) > 5:
        return t[:-3]+"y"
    if t.endswith("s") and not t.endswith("ss") and len(t) > 4:
        return t[:-1]
    return t


def compile_terms(vocabulary):
    return {k:tuple((t.rstrip("*"),t.endswith("*")) for t in terms.split())
            for k,terms in vocabulary.items()}


ALIASES = compile_terms(CONCEPTS)
COLOR_ALIASES = compile_terms({k:v[0] for k,v in COLORS.items()})


@lru_cache(maxsize=1)
def alias_lookup():
    exact = defaultdict(set)
    stemmed = defaultdict(set)
    prefixes = defaultdict(list)
    for concept, alternatives in ALIASES.items():
        for word, inflectable in alternatives:
            if inflectable:
                prefixes[word[0]].append((word, concept))
            else:
                exact[word].add(concept)
                stemmed[stem(word)].add(concept)
    return exact, stemmed, prefixes


@lru_cache(maxsize=4096)
def token_concepts(t):
    exact, stemmed, prefixes = alias_lookup()
    shared = exact.get(t, set()) | stemmed.get(stem(t), set())
    shared.update(k for prefix,k in prefixes.get(t[:1], ()) if t.startswith(prefix))
    return frozenset(shared)


def feats(ws):
    keys = {stem(t) for t in ws if t not in STOP and len(t) > 2}
    concepts = set().union(*(token_concepts(t) for t in ws))
    keys.update("@" + v for v in concepts)
    return keys


def signed_words(text):
    negated = 0
    for t in words(text):
        if t in NEGATE:
            negated = 3
        elif t in CONTRAST:
            negated = 0
        else:
            yield t, bool(negated)
            negated = max(0, negated - 1)


def query_features(text):
    positive, excluded = [], []
    color = None
    for t, negative in signed_words(text):
        if negative:
            excluded.append(t)
        else:
            positive.append(t)
            if color is None:
                for name,alist in COLOR_ALIASES.items():
                    if any(t.startswith(w) if pref else t==w for w,pref in alist):
                        color=COLORS[name][1]
                        break
    return feats(positive), feats(excluded), color


@lru_cache(maxsize=1)
def lexical_index():
    rows = {}
    frequency = Counter()
    for oid,item in native.labels().items():
        title = feats(words(item["english"] + " " + item["identity"]))
        cues = feats(words(item["recognizable"]) + item["forms"] + item["finish_hints"])
        if str(oid) in native.index()[0]["rows"]:
            frequency.update(title | cues)
            rows[oid]=(title,cues)
    size = len(rows)
    return rows, {k:log(1 + (size-n+.5)/(n+.5)) for k,n in frequency.items()}


def lex_rank(text):
    q, no, color = query_features(text)
    index, idf = lexical_index()
    q = q & idf.keys()
    if not q:
        return [], color
    # Reduce the effect of seeing both a literal and its conceptual alias once.
    boost = {v:(.79 if v.startswith("@") else 1.0) * idf[v] for v in q}
    concepts = {v for v in q if v.startswith("@") and v[1:] not in WEAK}
    ranked = []
    for oid,(title,cues) in index.items():
        a,b = q & title, q & cues
        overlap = a | b
        if len(overlap) < 2 or len((a & concepts) | (b & concepts)) == 0:
            continue
        score = sum(boost[x] for x in sorted(a)) + .55 * sum(boost[x] for x in sorted(b-a))
        score -= .42 * sum(idf.get(x,0) for x in sorted(no & (title | cues)))
        if "@cluster" in q:
            score += 2.9 if "cluster" in native.labels()[oid]["forms"] else -.55
        if score > 0.8:
            ranked.append((oid,score,tuple(sorted(a | b))))
    return sorted(ranked,key=lambda r:(-r[1],r[0])),color


def geometry_pool(ids, request, budget):
    # The stock fit solver is kept independent; bounded calls return every
    # eligible record in a chunk, not merely its highest-scoring examples.
    spec = {k:v for k,v in request.items()
            if k not in {"query","mode","limit","blind","ids","like","similarity"}}
    # A long paraphrase can add candidates but cannot relax shape/cardinality
    # filters that the native parser ordinarily applies *from the query*.
    required = set()
    terms = list(signed_words(request.get("query", "")))
    for token, negative in terms:
        key = native.ALIASES.get(token, token)
        if key == "cluster" or "cluster" in token_concepts(token):
            required.add("single" if negative else "cluster")
        elif key in {"single", "solid"} and not negative:
            required.add(key)
    if {"single", "cluster"} <= required:
        # A cluster may deliberately be *one native asset*. Linguistic item
        # counts and the number of project records are not interchangeable.
        # An explicit --single is still enforced independently by the solver.
        containers = {"asset", "model", "mesh", "prop", "file", "объект", "модель", "ассет", "меш", "файл"}
        if any(not neg and native.ALIASES.get(t, t) == "single" and not next_neg and noun in containers
               for (t, neg), (noun, next_neg) in zip(terms, terms[1:])):
            required.remove("single")
    if required:
        spec["query"] = " ".join(sorted(required))
    ids = [i for i in ids if not request.get("ids") or i in request["ids"]]
    for start in range(0,len(ids),24):
        batch = ids[start:start+24]
        yield from native.find({**spec,"mode":"form","ids":batch,"limit":len(batch)},baseline=budget)["results"]


def blind(row):
    omit = {"name","identity","english","recognizable","category","finish_hints","building_access"}
    row = {k:v for k,v in row.items() if k not in omit}
    if "patch" in row["fit"]:
        row["fit"] = {**row["fit"],"patch":{k:v for k,v in row["fit"]["patch"].items() if k!="material"}}
    return row


def refine_description(request, original, *, budget=None):
    """Rerank lexical fallback only; the caller has already validated the request."""
    if request.get("mode") == "literal" or request.get("like") is not None or request.get("ids"):
        return original
    # Textual similarity never replaces the already-validated physical path.
    if request.get("face_cm") or request.get("size_cm") or request.get("min_opening_cm"):
        return original
    t = request.get("query","").strip()
    if request.get("mode")=="form" or len(words(t))<4 or original["identity_matches"]:
        return original
    # The native parser treats numeric tokens as strict identifiers. Never
    # silently replace a failed numeric lookup with other catalogue IDs.
    if any(token.isdecimal() for token in native.parse(t)):
        return original
    ranked,color=lex_rank(t)
    if not ranked:
        return original
    data,_=native.index()
    # Assess all ranked catalogue hits before dropping any on fit or budget.
    scores={oid:(score,tags) for oid,score,tags in ranked}
    result=[]
    positive_solid = any(not neg and native.ALIASES.get(term, term) == "solid"
                         for term, neg in signed_words(t))
    for r in geometry_pool([x[0] for x in ranked],request,budget):
        score,tags=scores[r["objectId"]]
        if color:
            row=data["rows"][str(r["objectId"])]
            # A coloured underside is not evidence about a specified roof face.
            # Record *which* face supplies the observation, even when the caller
            # did not fix a side and the default geometry preview shows another.
            evidence = []
            for side, face in row["faces"].items():
                if request.get("side") and side != request["side"]:
                    continue
                if positive_solid and face["fill"] < .94:
                    continue
                if not face["fill"] or face["known"] <= .45*face["fill"] or "rgb" not in face:
                    continue
                delta = sum((x-y)**2 for x,y in zip(color,face["rgb"]))
                evidence.append((delta, side, face))
            if not evidence:
                continue
            delta, side, f = min(evidence, key=lambda item: item[:2])
            score -= 1.55*sqrt(delta)/160
            r = {**r, "color_match": {"side": side, "rgb": f["rgb"],
                                      "known_fraction": round(f["known"]/f["fill"], 3)}}
        result.append((score,r["objectId"],{**r,"retrieval_evidence":list(tags)}))
    result.sort(key=lambda item:(-item[0],item[1]))
    if not result:
        return original
    top = native._diverse([r for _,_,r in result],request.get("limit",5))
    inferred = set().union(*(r["retrieval_evidence"] for r in top))
    unresolved = [w for w in original["unmatched_terms"]
                  if stem(w) not in inferred and not ({"@" + c for c in token_concepts(w)} & inferred)]
    return {
        **original, "status":"matched", "property_matches":len(result), "unmatched_terms":unresolved,
        "results":top, "retrieval_evidence":"deterministic_bilingual_terms_and_catalogue_cues",
    }


def output(original, rows, request, **evidence):
    limit=request.get("limit",5)
    top=native._diverse(rows,limit)
    if request.get("blind"):
        top=[blind(r) for r in top]
    return {**original,**evidence,"status":"matched" if top else "no_matches",
            "results":top,"native_written":False}
