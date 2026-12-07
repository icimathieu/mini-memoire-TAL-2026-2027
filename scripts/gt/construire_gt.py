"""Construit la vérité de terrain de structuration : chaque LIGNE PERO étiquetée par l'article Impresso qui la contient.

Entrées (data/, cf. CLAUDE.md §4) :
  - OCR PERO brut : ocr_pero/<corpus>/<titre>/<année>/<numero_id>/fNN.json
  - structure Impresso par numéro (items avec `regionCoordinates` en pixels de l'image NATIVE Gallica,
    texte intégral `content` pour le cas A, `snippet` seulement pour le cas B)
  - gt/dims_max.tsv : taille des images `max` d'openapi (= ½ native, vérifié : 2654×3702 ↔ info.json 5309×7404)

Trois étapes par numéro :
  1. GÉOMÉTRIE — chaque ligne PERO, ramenée dans le repère natif, va à l'item qui recouvre la plus grande
     part de son aire (≥ 0,5). C'est la méthode du pilote (`projeter_impresso.py`).
  2. TEXTE (seulement si l'item a son texte intégral) — une ligne AMBIGUË (recouvrement < 0,7, ou 2ᵉ item
     ≥ 0,2) est cherchée dans le texte des items candidats (ceux qui la touchent, sinon ceux de la page à
     < 150 px) : `partial_ratio` de rapidfuzz. On ne change l'étiquette géométrique que si le texte la
     contredit nettement (score ≥ 90 et ≥ 15 points d'avance) ; `attribution` dit d'où vient l'étiquette.
  3. CONTRÔLE par article : longueurs PERO / Impresso, ressemblance des 20 premiers et 20 derniers mots
     (frontières), recouvrement des mots ; similarité au `snippet` quand le texte est masqué.

Classes de ligne (`classe`) : type Impresso de l'item (`ar` article, `ad` publicité, `tb` tableau, …),
`hors_article` (page structurée mais ligne hors de tout item : titre de une, abonnements, folio),
`page_sans_item` (page sans aucun item Impresso : à exclure, on ne sait rien d'elle).

Sorties : gt/<corpus>/<titre>/<année>/<issueId>.lignes.jsonl et .articles.jsonl, gt/<corpus>/numeros.csv.

Usage : uv run python scripts/gt/construire_gt.py --corpus campagne_A [--media jdpl] [--limit 20] [--workers 6]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from rapidfuzz import fuzz

DATA = Path(__file__).resolve().parents[2] / "data"
SEUIL_GEO = 0.5          # part minimale de l'aire d'une ligne dans un item
AMBIGU_PART1 = 0.7       # en dessous : on consulte le texte
AMBIGU_PART2 = 0.2       # 2ᵉ item au moins aussi présent : on consulte le texte
MARGE_CANDIDATS = 150    # px natifs : voisinage pour les lignes qui ne touchent aucun item
SCORE_TEXTE = 90         # partial_ratio minimal pour une attribution par le texte
AVANCE_TEXTE = 15        # avance minimale sur l'item géométrique pour le contredire
BORD = 0.015            # ligne à moins de 1,5 % du bord gauche/droit : souvent la page voisine du scan
LONG_MIN = 12            # caractères normalisés minimaux pour juger une ligne par son texte
N_BORD = 20              # mots comparés en début et fin d'article
REDACTED = "[REDACTED]"


def norm(s: str) -> str:
    s = re.sub(r"-\s*\n\s*", "", s)
    s = re.sub(r"[^\w]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def aire_inter(a, b) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def distance(a, b) -> float:
    dx = max(0.0, a[0] - b[2], b[0] - a[2])
    dy = max(0.0, a[1] - b[3], b[1] - a[3])
    return max(dx, dy)


def texte_integral(item: dict) -> str | None:
    c = item["text"].get("content")
    if not c or REDACTED in c:
        return None
    return c


# ---------------------------------------------------------------------------------------------- entrées

def charger_dims() -> dict:
    """numero_id -> {folio: (largeur native, hauteur native)}"""
    dims = defaultdict(dict)
    with open(DATA / "gt" / "dims_max.tsv") as f:
        for l in f:
            chemin, w, h = l.rstrip("\n").split("\t")
            if not w:
                continue
            p = Path(chemin)
            folio = int(p.stem.split("_")[1])
            dims[p.parent.name][folio] = (2 * int(w), 2 * int(h))
    return dims


def lister_numeros(corpus: str) -> list[dict]:
    """issueId, media, titre (dossier OCR), annee, numero_id, ark, items (chemin), ocr (dossier)."""
    ocr_racine = DATA / "ocr_pero" / corpus
    ocr = {p.name: p for p in ocr_racine.glob("*/*/*") if p.is_dir()}
    out = []
    if corpus == "campagne_A":
        with open(DATA / "impresso" / "index_cas_A.csv") as f:
            for r in csv.DictReader(f):
                out.append(dict(issueId=r["issueId"], media=r["media"], annee=r["annee"], numero_id=r["numero_id"],
                                ark=r["ark"], tranche=r["tranche"], items=DATA / r["fichier"],
                                ocr=ocr.get(r["numero_id"])))
    elif corpus == "echantillon_112":
        with open(DATA / "impresso" / "echantillon_112" / "echantillon.csv") as f:
            for r in csv.DictReader(f):
                out.append(dict(issueId=r["issueId"], media=r["media"], annee=r["annee"], numero_id=r["numero_id"],
                                ark=r["ark"], tranche=f"echantillon_{r['strate']}",
                                items=DATA / "impresso" / "echantillon_112" / "items" / f"{r['issueId']}.jsonl",
                                ocr=ocr.get(r["numero_id"])))
    else:
        raise SystemExit(f"corpus inconnu : {corpus}")
    return out


# ---------------------------------------------------------------------------------------------- numéro

def traiter(n: dict, dims_numero: dict, sortie: Path) -> dict:
    res = {k: n[k] for k in ("issueId", "media", "annee", "tranche", "numero_id")}
    if n["ocr"] is None:
        return res | {"statut": "sans_ocr"}
    items = [json.loads(l) for l in open(n["items"], encoding="utf-8")]
    items = [a for a in items if a.get("issueId", n["issueId"]) == n["issueId"]]
    meta = {a["id"]: a for a in items}
    integral = {a["id"]: texte_integral(a) for a in items}
    norm_txt = {i: norm(t) for i, t in integral.items() if t}

    # rectangles natifs par folio : (item, rect, rang de la région dans l'item)
    rects = defaultdict(list)
    union = defaultdict(dict)  # folio -> item -> rect englobant
    hors_ark = 0
    for a in items:
        k = 0
        for p in a["facsimile"]["pages"]:
            url = p["iiif"]["manifestUrl"]
            if f"/{n['ark']}/" not in url:
                hors_ark += 1
                continue
            for x, y, w, h in p.get("regionCoordinates") or []:
                r = (x, y, x + w, y + h)
                rects[p["number"]].append((a["id"], r, k))
                u = union[p["number"]].get(a["id"])
                union[p["number"]][a["id"]] = r if u is None else (min(u[0], r[0]), min(u[1], r[1]), max(u[2], r[2]), max(u[3], r[3]))
                k += 1

    # mêmes rectangles en tableau numpy, pour calculer d'un coup les recouvrements d'une ligne
    tab = {f: np.array([r for _, r, _ in rs], dtype=float) for f, rs in rects.items()}

    lignes, n_pages, pages_sans_dims = [], 0, 0
    for fj in sorted(n["ocr"].glob("f*.json"), key=lambda p: int(p.stem[1:])):
        page = json.loads(fj.read_text(encoding="utf-8"))
        folio = page["folio"]
        n_pages += 1
        if folio not in dims_numero:
            pages_sans_dims += 1
            continue
        wn, hn = dims_numero[folio]
        wi = page["image_dimensions"]["width"]
        sx, sy = wn / wi, hn / page["image_dimensions"]["height"]
        a_items = bool(rects.get(folio))
        regions = sorted(page["regions"], key=lambda r: (r.get("reading_order") is None, r.get("reading_order") or 0))
        rang = 0
        for r in regions:
            for li in r["lines"]:
                x0, y0, x1, y1 = li["bbox"]
                b = (x0 * sx, y0 * sy, x1 * sx, y1 * sy)
                aire = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
                cumul, k_max = defaultdict(float), {}
                if folio in tab:
                    R = tab[folio]
                    inter = (np.clip(np.minimum(b[2], R[:, 2]) - np.maximum(b[0], R[:, 0]), 0, None)
                             * np.clip(np.minimum(b[3], R[:, 3]) - np.maximum(b[1], R[:, 1]), 0, None))
                    for j in np.flatnonzero(inter):
                        iid, _, k = rects[folio][j]
                        ai = float(inter[j])
                        cumul[iid] += ai
                        if ai > k_max.get(iid, (0.0, 0))[0]:
                            k_max[iid] = (ai, k)
                classement = sorted(cumul.items(), key=lambda kv: -kv[1])
                i1, p1 = (classement[0][0], classement[0][1] / aire) if classement else (None, 0.0)
                i2, p2 = (classement[1][0], classement[1][1] / aire) if len(classement) > 1 else (None, 0.0)
                geo = i1 if p1 >= SEUIL_GEO else None
                final, attribution, scores = geo, ("geo" if geo else None), None

                txt = norm(li["transcription"])
                if a_items and norm_txt and len(txt) >= LONG_MIN and (p1 < AMBIGU_PART1 or p2 >= AMBIGU_PART2):
                    cands = [i for i, _ in classement]
                    if not cands:
                        cands = [i for i, u in union[folio].items() if distance(b, u) <= MARGE_CANDIDATS]
                    scores = {i: fuzz.partial_ratio(txt, norm_txt[i]) for i in cands if i in norm_txt}
                    if scores:
                        t, st = max(scores.items(), key=lambda kv: kv[1])
                        sg = scores.get(geo, 0.0) if geo else 0.0
                        if t != geo and st >= SCORE_TEXTE and st - sg >= AVANCE_TEXTE:
                            final, attribution = t, "texte"
                        scores = {i: round(s, 1) for i, s in scores.items()}

                if final:
                    classe = meta[final]["text"].get("itemType") or "autre"
                else:
                    classe = "hors_article" if a_items else "page_sans_item"
                lignes.append({
                    "issueId": n["issueId"], "folio": folio, "rang": rang,
                    "bord_page": x0 < BORD * wi or x1 > (1 - BORD) * wi,
                    "region": li["id"].split("_")[0], "zone": r.get("zone"), "line_id": li["id"],
                    "bbox": [round(v, 1) for v in li["bbox"]], "texte": li["transcription"],
                    "confiance": round(li["confidence"], 4) if li.get("confidence") is not None else None,
                    "item_id": final, "classe": classe, "attribution": attribution,
                    "item_geo": i1, "recouvrement": round(p1, 3), "item_2": i2, "recouvrement_2": round(p2, 3),
                    "region_impresso": k_max[final][1] if final in k_max else None,
                    "scores_texte": scores,
                })
                rang += 1

    # ----- articles : texte PERO dans l'ordre des régions Impresso, contrôles
    par_item = defaultdict(list)
    for l in lignes:
        if l["item_id"]:
            par_item[l["item_id"]].append(l)
    articles = []
    for a in items:
        ls = sorted(par_item.get(a["id"], []),
                    key=lambda l: (l["region_impresso"] if l["region_impresso"] is not None else 10**6, l["folio"], l["rang"]))
        texte = "\n".join(l["texte"] for l in ls)
        tp = norm(texte).split()
        rec = {
            "item_id": a["id"], "issueId": n["issueId"], "item_type": a["text"].get("itemType"),
            "titre": a["text"].get("title"), "pages": [p["number"] for p in a["facsimile"]["pages"]],
            "n_regions": sum(len(p.get("regionCoordinates") or []) for p in a["facsimile"]["pages"]),
            "n_lignes_pero": len(ls), "n_lignes_texte": sum(1 for l in ls if l["attribution"] == "texte"),
            "mots_pero": len(tp), "texte_integral_impresso": integral[a["id"]] is not None,
        }
        if integral[a["id"]]:
            ti = norm_txt[a["id"]].split()
            ci, cp = Counter(ti), Counter(tp)
            inter = sum((ci & cp).values())
            rec |= {
                "mots_impresso": len(ti),
                "ratio_mots": round(len(tp) / len(ti), 3) if ti else None,
                "rappel_mots": round(inter / len(ti), 3) if ti else None,
                "precision_mots": round(inter / len(tp), 3) if tp else None,
                "sim_debut": round(fuzz.ratio(" ".join(ti[:N_BORD]), " ".join(tp[:N_BORD])) / 100, 3) if ti and tp else 0.0,
                "sim_fin": round(fuzz.ratio(" ".join(ti[-N_BORD:]), " ".join(tp[-N_BORD:])) / 100, 3) if ti and tp else 0.0,
            }
        snip = a["text"].get("snippet") or ""
        if snip and tp:
            ns = norm(snip)
            rec["sim_snippet"] = round(fuzz.ratio(ns, " ".join(tp)[: int(len(ns) * 1.15) + 5]) / 100, 3)
        rec["texte_pero"] = texte
        articles.append(rec)

    # ----- écriture
    d = sortie / n["media"] / n["annee"]
    d.mkdir(parents=True, exist_ok=True)
    for suffixe, recs in ((".lignes.jsonl", lignes), (".articles.jsonl", articles)):
        tmp = d / f"{n['issueId']}{suffixe}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for x in recs:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        os.replace(tmp, d / f"{n['issueId']}{suffixe}")

    c = Counter(l["classe"] for l in lignes)
    att = Counter(l["attribution"] for l in lignes)
    structurees = [l for l in lignes if l["classe"] != "page_sans_item"]
    utiles = [l for l in structurees if not l["bord_page"]]
    ar = [x for x in articles if x["item_type"] == "ar"]
    return res | {
        "statut": "ok", "pages_ocr": n_pages, "pages_sans_dims": pages_sans_dims,
        "pages_sans_item": len({l["folio"] for l in lignes if l["classe"] == "page_sans_item"}),
        "items_hors_ark": hors_ark, "lignes": len(lignes), "lignes_structurees": len(structurees),
        "lignes_geo": att["geo"], "lignes_texte": att["texte"], "lignes_hors_article": c["hors_article"],
        "part_attribuee": round((att["geo"] + att["texte"]) / len(structurees), 4) if structurees else None,
        "lignes_bord": sum(1 for l in structurees if l["bord_page"]),
        "part_attribuee_hors_bord": round(sum(1 for l in utiles if l["item_id"]) / len(utiles), 4) if utiles else None,
        "items": len(items), "items_sans_ligne": sum(1 for x in articles if x["n_lignes_pero"] == 0),
        "articles": len(ar), "texte_integral": sum(1 for x in articles if x["texte_integral_impresso"]),
    }


def _job(args):
    n, dims_numero, sortie = args
    try:
        return traiter(n, dims_numero, sortie)
    except Exception as e:  # un numéro en échec ne doit pas arrêter la passe
        return {k: n[k] for k in ("issueId", "media", "annee", "tranche", "numero_id")} | {"statut": f"erreur: {e!r}"[:300]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", required=True, choices=["campagne_A", "echantillon_112"])
    ap.add_argument("--media", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    dims = charger_dims()
    numeros = lister_numeros(args.corpus)
    if args.media:
        numeros = [n for n in numeros if n["media"] == args.media]
    if args.limit:
        numeros = numeros[: args.limit]
    sortie = DATA / "gt" / args.corpus
    jobs = [(n, dims.get(n["numero_id"], {}), sortie) for n in numeros]
    resumes = []
    with Pool(args.workers) as pool:
        for i, r in enumerate(pool.imap_unordered(_job, jobs, chunksize=4), 1):
            resumes.append(r)
            if i % 200 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)}", file=sys.stderr, flush=True)
    champs = sorted({k for r in resumes for k in r}, key=lambda k: list(resumes[0]).index(k) if k in resumes[0] else 99)
    nom = "numeros.csv" if not (args.media or args.limit) else "numeros_partiel.csv"
    with open(sortie / nom, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=champs)
        w.writeheader()
        for r in sorted(resumes, key=lambda r: r["issueId"]):
            w.writerow(r)
    print(Counter(r["statut"].split(":")[0] for r in resumes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
