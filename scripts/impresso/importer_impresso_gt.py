#!/usr/bin/env python3
"""Range les numéros Impresso retenus pour la vérité de terrain : <out>/<media>/<AAAA>/<AAAA-MM-JJ>.jsonl.

Entrée : les JSON Impresso (`.jsonl.zst` par mois sur rog, ou `.jsonl` par jour du datathon 1934) et le CSV
par numéro produit par `expertiser_impresso.py`. Un numéro est retenu s'il est « structuré » (vraie OLR) et,
par défaut, à « texte complet » (100 % des items en clair). Une ligne = un item Impresso, JSON inchangé.
Plusieurs éditions d'un même jour (…-a, …-b) vont dans le même fichier. Doublons d'id retirés.
Idempotent : chaque fichier-jour est réécrit en entier (fichier temporaire + renommage).
Python standard seulement (+ commande `zstd` pour les .zst).
"""
import argparse, csv, glob, json, os, subprocess
from collections import defaultdict


def lignes(path):
    if path.endswith(".zst"):
        p = subprocess.Popen(["zstd", "-dc", path], stdout=subprocess.PIPE)
        yield from p.stdout
        p.wait()
    else:
        with open(path, "rb") as f:
            yield from f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--racine", required=True)
    ap.add_argument("--glob", required=True)
    ap.add_argument("--numeros", required=True, help="CSV par numéro de expertiser_impresso.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sans-texte-ok", action="store_true", help="retenir aussi les numéros structurés sans texte")
    a = ap.parse_args()

    retenus = set()
    for r in csv.DictReader(open(a.numeros)):
        if r["structure"] == "1" and (a.sans_texte_ok or r["texte_complet"] == "1"):
            retenus.add(r["issueId"])
    medias = {i.split("-")[0] for i in retenus}

    n_items = n_jours = 0
    for f in sorted(glob.glob(os.path.join(a.racine, a.glob))):
        if os.path.relpath(f, a.racine).split(os.sep)[0] not in medias:
            continue
        jours = defaultdict(dict)  # (media, date) -> {id: ligne}
        for l in lignes(f):
            try:
                d = json.loads(l)
            except ValueError:
                continue
            iss = d.get("issueId") or d["id"].rsplit("-i", 1)[0]
            if iss not in retenus:
                continue
            m, y, mo, j = iss.split("-")[:4]
            jours[(m, f"{y}-{mo}-{j}")][d["id"]] = l if l.endswith(b"\n") else l + b"\n"
        for (m, date), items in jours.items():
            dest = os.path.join(a.out, m, date[:4], f"{date}.jsonl")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest + ".tmp", "wb") as fo:
                fo.writelines(items[k] for k in sorted(items))
            os.replace(dest + ".tmp", dest)
            n_items += len(items)
            n_jours += 1
    print(f"numéros retenus={len(retenus)} fichiers-jour écrits={n_jours} items={n_items}")


if __name__ == "__main__":
    main()
