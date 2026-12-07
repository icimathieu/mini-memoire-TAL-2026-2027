"""Prépare l'entrée du scraper IIIF éprouvé (scraping_pdf) pour les numéros de l'échantillon.

Réutilise tel quel `scraping_pdf/scripts/pipeline_manifest_iiif/scraping_images_gallica.py` :
il lui faut un JSON `{"items": [...]}` et un manifeste synthétique par numéro
(`manifests/<titre>/<numero_id>.manifest.json`), générés ici par `manifest_synthetique()` de
`construire_entree_presse.py`.

Seul écart avec la campagne presse : le service image. `gallica.bnf.fr/iiif` renvoie un challenge
Cloudflare (403) depuis 11/2026 ; `openapi.bnf.fr/iiif/image/v3` répond, mais plafonne à 1500 px toute
taille explicite (`!2864,2864` -> 1043×1500). Seuls `max` / `pct:50` donnent la demi-résolution native
(~2500×3600). On télécharge donc en `max` (quality `default`, pas `native` : IIIF v3) puis on réduit
en local à 2864 px de côté long (`reduire_2864.py`) = mêmes dimensions que le corpus océrisé.

Usage : uv run python src/preparer_scraping.py --echantillon data/echantillon/echantillon.csv --out data/scraping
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


def charger_construire_entree():
    p = SCRAPING_PDF / "scripts/pipeline_presse/construire_entree_presse.py"
    spec = importlib.util.spec_from_file_location("construire_entree_presse", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.BASE_IIIF = BASE_OPENAPI  # manifest_synthetique() lit ce global à l'appel
    return m


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--echantillon", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    m = charger_construire_entree()
    pages_idx = {}
    with open(INDEX_PRESSE, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["pages_gallica"]:
                pages_idx[r["ark"]] = int(r["pages_gallica"])

    items = []
    with open(args.echantillon, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            pages = pages_idx[r["ark"]]
            items.append({
                "revue": r["titre"], "numero_id": r["numero_id"], "issue_ark": r["ark"],
                "date": r["date"], "year": int(r["annee"]), "pages_total": pages,
                "status": "a_traiter", "pipeline_status": "a_traiter",
                "impresso_issue": r["issueId"], "strate": r["strate"],
            })
            mp = args.out / "manifests" / r["titre"] / f"{r['numero_id']}.manifest.json"
            mp.parent.mkdir(parents=True, exist_ok=True)
            mp.write_text(json.dumps(m.manifest_synthetique(r["ark"], pages)))
    (args.out / "input").mkdir(parents=True, exist_ok=True)
    payload = {"source": "structuration/mini-memoire-TAL : échantillon Impresso (selectionner_echantillon.py)",
               "total": len(items), "total_pages": sum(i["pages_total"] for i in items), "items": items}
    (args.out / "input" / "echantillon_impresso.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1))
    print(f"{len(items)} numéros, {payload['total_pages']} pages -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
