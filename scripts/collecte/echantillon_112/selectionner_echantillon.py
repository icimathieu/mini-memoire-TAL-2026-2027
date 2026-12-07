"""Tire l'échantillon de numéros de presse qui servira de vérité de terrain (segmentation Impresso).

Tourne LÀ OÙ SONT les JSON Impresso (rog : /data/corpus_memoire/2026_impresso_presse/json/),
avec le python3 système (aucune dépendance : décompression par la commande `zstd`).
Aucun accès réseau.

Strates : titre × année. Pour chaque (titre, année) tirée, on garde :
  - N_HASARD numéros tirés au hasard ;
  - N_PASTEUR numéros dont au moins un item mentionne « Pasteur » (personne ou organisation
    reconnue par le NER Impresso), pour préparer la 2ᵉ partie (classification des articles).
Seuls les titres dont Impresso fournit une VRAIE segmentation en articles (OLR, `itemType`
ar/ad/tb, plusieurs régions par item) sont utilisables ; les titres « Table / Unknown type »
(le_temps, figaro1854, lapresse…) n'ont qu'un bloc par item et sont exclus.

Sorties dans --out :
  echantillon.csv      1 ligne par numéro retenu (issueId, ark, strate, nb items, pages couvertes…)
  items/<issueId>.jsonl  les items Impresso complets de chaque numéro retenu (= la vérité de terrain brute)
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import subprocess
from collections import defaultdict
from pathlib import Path

# titre Impresso -> (titre du corpus Gallica, années disponibles chez nous)
TITRES = {
    "lematin": ("le_matin", range(1884, 1915)),
    "lepetitparisien": ("le_petit_parisien", [a for a in range(1876, 1915) if a not in (1890, 1891)]),
    "legaulois": ("le_gaulois", range(1870, 1915)),
    "jdpl": ("le_journal_des_debats_politiques_et_litteraires", range(1878, 1902)),
    "oerennes": ("ouest_eclair_ed_de_rennes", range(1899, 1903)),  # téléchargement Impresso arrêté en 1902-08
}
RE_PASTEUR = re.compile(r"\bPasteur\b")


def lire_mois(f: Path):
    p = subprocess.run(["zstd", "-dc", str(f)], capture_output=True, check=True)
    for l in p.stdout.splitlines():
        if l.strip():
            yield json.loads(l)


def mentionne_pasteur(a: dict) -> bool:
    m = (a.get("semanticEnrichments") or {}).get("mentions") or {}
    for cat in ("persons", "organisations"):
        for x in m.get(cat) or []:
            if RE_PASTEUR.search(x.get("surfaceForm") or ""):
                return True
    return False


def ark_de(a: dict) -> str | None:
    for p in a["facsimile"]["pages"]:
        u = (p.get("iiif") or {}).get("manifestUrl") or ""
        m = re.search(r"ark:/12148/(bpt6k\w+)/f\d+", u)
        if m:
            return m.group(1)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json-root", type=Path, default=Path("/data/corpus_memoire/2026_impresso_presse/json"))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--annees-par-titre", type=int, default=6)
    ap.add_argument("--n-hasard", type=int, default=2)
    ap.add_argument("--n-pasteur", type=int, default=2)
    ap.add_argument("--graine", type=int, default=20261127)
    args = ap.parse_args()

    rnd = random.Random(args.graine)
    (args.out / "items").mkdir(parents=True, exist_ok=True)
    lignes = []
    for media, (titre, annees) in TITRES.items():
        annees = [a for a in annees if (args.json_root / media / str(a)).is_dir()]
        if not annees:
            continue
        k = min(args.annees_par_titre, len(annees))
        # années réparties sur toute la période (une par tranche), pas k années voisines
        tranches = [annees[i * len(annees) // k:(i + 1) * len(annees) // k] for i in range(k)]
        choix = sorted(rnd.choice(t) for t in tranches if t)
        for an in choix:
            numeros = defaultdict(list)
            for f in sorted((args.json_root / media / str(an)).glob("*.jsonl.zst")):
                for a in lire_mois(f):
                    numeros[a["issueId"]].append(a)
            # un numéro n'est utilisable que s'il a de vrais articles segmentés
            ok = {i: its for i, its in numeros.items()
                  if sum(1 for a in its if a["text"].get("itemType") == "ar") >= 5 and ark_de(its[0])}
            avec_p = sorted(i for i, its in ok.items() if any(mentionne_pasteur(a) for a in its))
            sans_p = sorted(set(ok) - set(avec_p))
            tir_p = rnd.sample(avec_p, min(args.n_pasteur, len(avec_p)))
            reste = sorted(set(ok) - set(tir_p))
            tir_h = rnd.sample(reste, min(args.n_hasard + (args.n_pasteur - len(tir_p)), len(reste)))
            for strate, tirage in (("pasteur", tir_p), ("hasard", tir_h)):
                for iid in sorted(tirage):
                    its = ok[iid]
                    pages = sorted({p["number"] for a in its for p in a["facsimile"]["pages"]})
                    date = its[0]["meta"]["date"][:10]
                    ark = ark_de(its[0])
                    lignes.append({
                        "issueId": iid, "media": media, "titre": titre, "annee": an, "date": date, "ark": ark,
                        "numero_id": f"{titre}_{date.replace('-', '')}_{ark}", "strate": strate,
                        "n_items": len(its),
                        "n_ar": sum(1 for a in its if a["text"].get("itemType") == "ar"),
                        "n_ad": sum(1 for a in its if a["text"].get("itemType") == "ad"),
                        "n_tb": sum(1 for a in its if a["text"].get("itemType") == "tb"),
                        "n_items_pasteur": sum(1 for a in its if mentionne_pasteur(a)),
                        "pages_couvertes": len(pages), "folio_max": max(pages),
                        "candidats_annee": len(ok), "candidats_pasteur_annee": len(avec_p),
                    })
                    with open(args.out / "items" / f"{iid}.jsonl", "w", encoding="utf-8") as fo:
                        for a in its:
                            fo.write(json.dumps(a, ensure_ascii=False) + "\n")
            print(f"{media} {an}: {len(ok)} numéros utilisables, {len(avec_p)} avec Pasteur -> "
                  f"{len(tir_p)} pasteur + {len(tir_h)} hasard", flush=True)

    with open(args.out / "echantillon.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(lignes[0].keys()))
        w.writeheader()
        w.writerows(lignes)
    print(f"{len(lignes)} numéros -> {args.out / 'echantillon.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
