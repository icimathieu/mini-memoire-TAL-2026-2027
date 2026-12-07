#!/usr/bin/env python3
"""Expertise des JSON Impresso : par (titre, année), découpage en articles (OLR) et texte.

Lit `<racine>/<media>/<AAAA>/<AAAA-MM>.jsonl.zst` (rog, via la commande `zstd`) ou des `.jsonl`
(datathon 1934, `--glob`). Python standard seulement (python3 système de rog).

Par numéro (issueId) on note : nb d'items, items avec texte en clair, items typés ar/ad/tb,
nb de régions, pages couvertes. Un numéro est dit
  - « structuré »  si >= 5 items ar et des items à plusieurs régions (vraie OLR, pas 1 bloc = 1 page) ;
  - « texte complet » si 100 % de ses items ont `text.content` en clair.
Sortie : CSV par (media, année) + CSV par numéro.
"""
import argparse, csv, glob, json, os, subprocess, sys
from collections import defaultdict


def lignes(path):
    if path.endswith(".zst"):
        p = subprocess.Popen(["zstd", "-dc", path], stdout=subprocess.PIPE)
        for l in p.stdout:
            yield l
        p.wait()
    else:
        with open(path, "rb") as f:
            yield from f


def a_texte(d):
    c = (d.get("text") or {}).get("content") or ""
    return bool(c) and "[REDACTED]" not in c[:40]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--racine", required=True)
    ap.add_argument("--glob", default="*/*/*.jsonl.zst")
    ap.add_argument("--out", required=True, help="préfixe des CSV de sortie")
    a = ap.parse_args()

    num = {}
    fichiers = sorted(glob.glob(os.path.join(a.racine, a.glob)))
    for i, f in enumerate(fichiers):
        vus = set()
        for l in lignes(f):
            try:
                d = json.loads(l)
            except ValueError:
                continue
            iss = d.get("issueId") or d["id"].rsplit("-i", 1)[0]
            r = num.get(iss)
            if r is None:
                media = (d.get("meta") or {}).get("mediaId") or iss.split("-")[0]
                r = num[iss] = dict(issueId=iss, media=media, annee=iss.split("-")[1], items=0, texte=0,
                                    ar=0, ad=0, tb=0, autre_type=0, multi_regions=0, regions=0, pages=set())
            if d["id"] in vus:
                continue  # doublon dans le fichier
            vus.add(d["id"])
            r["items"] += 1
            r["texte"] += a_texte(d)
            t = (d.get("text") or {}).get("itemType")
            r[t if t in ("ar", "ad", "tb") else "autre_type"] += 1
            nreg = 0
            for p in (d.get("facsimile") or {}).get("pages") or []:
                nreg += len(p.get("regionCoordinates") or [])
                r["pages"].add(p.get("number") or p.get("id"))
            r["regions"] += nreg
            r["multi_regions"] += nreg > 1
        if i % 50 == 0:
            print(f"{i+1}/{len(fichiers)} {f} numeros={len(num)}", file=sys.stderr, flush=True)

    champs = ["issueId", "media", "annee", "items", "texte", "ar", "ad", "tb", "autre_type", "multi_regions",
              "regions", "pages", "structure", "texte_complet"]
    agg = defaultdict(lambda: defaultdict(int))
    with open(a.out + "_numeros.csv", "w", newline="") as fo:
        w = csv.DictWriter(fo, champs, extrasaction="ignore")
        w.writeheader()
        for r in num.values():
            r["pages"] = len(r["pages"])
            r["structure"] = int(r["ar"] >= 5 and r["multi_regions"] > 0)
            r["texte_complet"] = int(r["items"] > 0 and r["texte"] == r["items"])
            w.writerow(r)
            g = agg[(r["media"], r["annee"])]
            g["numeros"] += 1
            g["numeros_structures"] += r["structure"]
            g["numeros_texte_complet"] += r["texte_complet"]
            g["numeros_structures_texte_complet"] += r["structure"] and r["texte_complet"]
            g["pages_structures_texte_complet"] += r["pages"] if (r["structure"] and r["texte_complet"]) else 0
            g["pages_structures"] += r["pages"] if r["structure"] else 0
            for k in ("items", "texte", "ar", "ad", "tb", "autre_type", "multi_regions", "pages"):
                g[k] += r[k]
    cols = ["numeros", "numeros_structures", "numeros_texte_complet", "numeros_structures_texte_complet",
            "pages", "pages_structures", "pages_structures_texte_complet",
            "items", "texte", "ar", "ad", "tb", "autre_type", "multi_regions"]
    with open(a.out + "_annees.csv", "w", newline="") as fo:
        w = csv.writer(fo)
        w.writerow(["media", "annee"] + cols)
        for (m, y), g in sorted(agg.items()):
            w.writerow([m, y] + [g[c] for c in cols])


if __name__ == "__main__":
    main()
