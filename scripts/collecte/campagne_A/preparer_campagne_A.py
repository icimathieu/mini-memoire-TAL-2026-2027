"""Prépare la campagne A (vérité de terrain « structuré + texte complet », data/index.csv) : entrées du scraper
éprouvé de scraping_pdf, manifestes synthétiques (service openapi.bnf.fr, cf. ../preparer_scraping.py) et
répartition des machines.

Scraping (2 IP publiques) : rog = jdpl + datathon 1934 ; chauffage = excelsior.
OCR : rog océrise sa part (lots), puis excelsior en partant de la FIN ; mcbook océrise excelsior en partant du
DÉBUT ; chacun saute ce que l'autre a déjà fait (vol de travail par les deux bouts, cf. ocr_boucle.sh).

Nombre de pages : `pages_gallica` de l'index presse du mémoire si le numéro y est, sinon le plus grand folio
cité par Impresso (`folio_max`).

Usage : ../../.venv/bin/python src/campagne_A/preparer_campagne_A.py --index data/index.csv --out data/campagne_A
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
from pathlib import Path

BASE_OPENAPI = "https://openapi.bnf.fr/iiif/image/v3/ark:/12148"
SCRAPING_PDF = Path("/Users/mathieu/Documents/memoire/code_memoire/scraping_pdf")
INDEX_PRESSE = Path("/Users/mathieu/Documents/memoire/corpus/index/presse.csv")
SCRAP = {"excelsior": "chauffage"}  # le reste -> rog


def charger_construire_entree():
    p = SCRAPING_PDF / "scripts/pipeline_presse/construire_entree_presse.py"
    spec = importlib.util.spec_from_file_location("construire_entree_presse", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE_IIIF = BASE_OPENAPI
    return m


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    m = charger_construire_entree()

    pages_gallica = {}
    with open(INDEX_PRESSE, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["pages_gallica"]:
                pages_gallica[r["ark"]] = int(r["pages_gallica"])

    par_machine: dict[str, list] = {"rog": [], "chauffage": []}
    affect = []
    for r in csv.DictReader(open(a.index, encoding="utf-8")):
        pg = pages_gallica.get(r["ark"])
        pages = max(pg or 0, int(r["folio_max"]))
        mach = SCRAP.get(r["media"], "rog")
        it = {"revue": r["media"], "numero_id": r["numero_id"], "issue_ark": r["ark"], "date": r["date"],
              "year": int(r["annee"]), "pages_total": pages, "status": "a_traiter", "pipeline_status": "a_traiter",
              "impresso_issue": r["issueId"], "tranche": r["tranche"]}
        par_machine[mach].append(it)
        affect.append({"issueId": r["issueId"], "numero_id": r["numero_id"], "media": r["media"],
                       "tranche": r["tranche"], "pages": pages,
                       "source_pages": "pages_gallica" if pg else "folio_max_impresso",
                       "machine_scraping": mach,
                       "ocr": "rog" if mach == "rog" else "rog_ou_mcbook"})
        mp = a.out / mach / "manifests" / r["media"] / f"{r['numero_id']}.manifest.json"
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(m.manifest_synthetique(r["ark"], pages)))

    tous = []
    for mach, items in par_machine.items():
        items.sort(key=lambda x: (x["revue"], x["date"], x["numero_id"]))
        tous += items
        (a.out / mach / "input").mkdir(parents=True, exist_ok=True)
        payload = {"source": f"structuration/mini-memoire-TAL : campagne A ({mach})", "total": len(items),
                   "total_pages": sum(i["pages_total"] for i in items), "items": items}
        (a.out / mach / "input" / "scrap.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1))
        print(f"{mach}: {len(items)} numéros, {payload['total_pages']} pages")
    meta = {"source": "campagne A : tous les numéros (--meta-json de l'OCR)", "total": len(tous),
            "total_pages": sum(i["pages_total"] for i in tous), "items": tous}
    commun = a.out / "commun"
    commun.mkdir(parents=True, exist_ok=True)
    (commun / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    # listes d'OCR : (revue numero_id pages), dans l'ordre de traitement
    with open(commun / "ocr_rog_propre.tsv", "w") as f:
        for i in par_machine["rog"]:
            f.write(f"{i['revue']}\t{i['numero_id']}\t{i['pages_total']}\n")
    with open(commun / "ocr_partage.tsv", "w") as f:  # mcbook lit du début, rog de la fin
        for i in par_machine["chauffage"]:
            f.write(f"{i['revue']}\t{i['numero_id']}\t{i['pages_total']}\n")
    with open(a.out / "affectation.csv", "w", newline="") as f:
        w = csv.DictWriter(f, list(affect[0].keys()))
        w.writeheader()
        w.writerows(affect)
    print(f"total: {meta['total']} numéros, {meta['total_pages']} pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
