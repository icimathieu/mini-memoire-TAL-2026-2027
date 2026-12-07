"""Bilan de la vérité de terrain construite par construire_gt.py : un tableau par tranche (titre/période).

Mesures :
  - lignes : total, part sur pages sans item, part en bord de page, classes (ar/ad/tb/hors_article)
  - attribution : part des lignes structurées (hors bord) rattachées à un item ; part corrigée par le texte
  - pureté des régions PERO : part des régions dont toutes les lignes (attribuées) vont au même item, et part des lignes
    perdues si l'on étiquetait la région entière par son item majoritaire (plafond d'un segmenteur « par bloc »)
  - contrôle des articles (`ar`, ≥ 30 mots Impresso, texte intégral) : médianes et q10 du rapport de longueur,
    de la ressemblance des débuts et des fins ; part des articles « suspects »
Sortie : data/gt/<corpus>/bilan.csv + affichage.

Usage : uv run python scripts/gt/bilan_gt.py --corpus campagne_A
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data"


def quantile(v, q):
    v = sorted(x for x in v if x is not None)
    return round(v[min(len(v) - 1, int(q * len(v)))], 3) if v else None


def suspect(a) -> bool:
    return a["ratio_mots"] < 0.8 or a["ratio_mots"] > 1.25 or min(a["sim_debut"], a["sim_fin"]) < 0.5


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default="campagne_A")
    args = ap.parse_args()
    racine = DATA / "gt" / args.corpus
    numeros = {r["issueId"]: r for r in csv.DictReader(open(racine / "numeros.csv"))}

    agg = defaultdict(lambda: defaultdict(float))
    arts = defaultdict(list)
    for issue, r in numeros.items():
        if r["statut"] != "ok":
            agg[r["tranche"]]["numeros_en_echec"] += 1
            continue
        t = r["tranche"]
        g = agg[t]
        g["numeros"] += 1
        g["pages"] += int(r["pages_ocr"])
        d = racine / r["media"] / r["annee"]
        regions = defaultdict(Counter)
        for l in map(json.loads, open(d / f"{issue}.lignes.jsonl", encoding="utf-8")):
            g["lignes"] += 1
            if l["classe"] == "page_sans_item":
                g["lignes_page_sans_item"] += 1
                continue
            if l["bord_page"]:
                g["lignes_bord"] += 1
                continue
            g["lignes_utiles"] += 1
            g[f"classe_{l['classe']}"] += 1
            if l["attribution"] == "texte":
                g["lignes_texte"] += 1
            if l["item_id"]:
                regions[(l["folio"], l["region"])][l["item_id"]] += 1
        for c in regions.values():
            g["regions"] += 1
            g["regions_pures"] += len(c) == 1
            g["lignes_en_region"] += sum(c.values())
            g["lignes_hors_majorite"] += sum(c.values()) - c.most_common(1)[0][1]
        for a in map(json.loads, open(d / f"{issue}.articles.jsonl", encoding="utf-8")):
            g["items"] += 1
            g[f"items_{a['item_type']}"] += 1
            g["items_sans_ligne"] += a["n_lignes_pero"] == 0
            if a["item_type"] == "ar" and a.get("mots_impresso", 0) >= 30 and a["n_lignes_pero"]:
                arts[t].append(a)

    lignes_sortie = []
    for t in sorted(agg):
        g, A = agg[t], arts[t]
        u = g["lignes_utiles"] or 1
        lignes_sortie.append({
            "tranche": t, "numeros": int(g["numeros"]), "pages": int(g["pages"]), "lignes": int(g["lignes"]),
            "part_page_sans_item": round(g["lignes_page_sans_item"] / g["lignes"], 3),
            "part_bord": round(g["lignes_bord"] / g["lignes"], 3),
            "lignes_utiles": int(g["lignes_utiles"]),
            "part_attribuee": round(1 - g["classe_hors_article"] / u, 3),
            "part_ar": round(g["classe_ar"] / u, 3), "part_ad": round(g["classe_ad"] / u, 3),
            "part_tb": round(g["classe_tb"] / u, 3), "part_hors_article": round(g["classe_hors_article"] / u, 3),
            "part_corrigee_texte": round(g["lignes_texte"] / u, 4),
            "regions_pures": round(g["regions_pures"] / max(1, g["regions"]), 3),
            "lignes_hors_majorite_region": round(g["lignes_hors_majorite"] / max(1, g["lignes_en_region"]), 3),
            "items": int(g["items"]), "items_ar": int(g["items_ar"]), "items_sans_ligne": int(g["items_sans_ligne"]),
            "articles_controles": len(A),
            "ratio_mots_med": quantile([a["ratio_mots"] for a in A], 0.5),
            "ratio_mots_q10": quantile([a["ratio_mots"] for a in A], 0.1),
            "sim_debut_med": quantile([a["sim_debut"] for a in A], 0.5),
            "sim_fin_med": quantile([a["sim_fin"] for a in A], 0.5),
            "sim_debut_q10": quantile([a["sim_debut"] for a in A], 0.1),
            "sim_fin_q10": quantile([a["sim_fin"] for a in A], 0.1),
            "articles_suspects": round(sum(suspect(a) for a in A) / max(1, len(A)), 3),
            "numeros_en_echec": int(g["numeros_en_echec"]),
        })
    with open(racine / "bilan.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(lignes_sortie[0]))
        w.writeheader()
        w.writerows(lignes_sortie)
    for r in lignes_sortie:
        print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
