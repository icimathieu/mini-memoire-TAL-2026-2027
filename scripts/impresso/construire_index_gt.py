#!/usr/bin/env python3
"""Range la vérité de terrain Impresso (cas A : structuré + texte complet) un fichier par numéro, et écrit data/index.csv.

Entrée : n'importe quel arbre de .jsonl d'items Impresso (ici les fichiers-jour de importer_impresso_gt.py).
Sortie : data/impresso/structure_texte/<media>/<AAAA>/<issueId>.jsonl (1 ligne = 1 item, JSON inchangé, trié par id)
         data/index.csv (1 ligne par numéro).
L'ARK et le nombre de pages Gallica viennent des URL IIIF des items (…/ark:/12148/<ark>/f<n>/info.json).
Python standard seulement. Idempotent (fichiers réécrits par .tmp + renommage).
"""
import argparse, csv, json, os, re
from collections import defaultdict
from pathlib import Path

RE_IIIF = re.compile(r"ark:/12148/(bpt6k[0-9a-z]+)/f(\d+)/")
TITRE_CORPUS = {"jdpl": "le_journal_des_debats_politiques_et_litteraires", "oerennes": "ouest_eclair_ed_de_rennes",
                "lematin": "le_matin", "lepetitparisien": "le_petit_parisien", "legaulois": "le_gaulois"}


def tranche(media, annee):
    if annee == 1934:
        return "datathon_1934"
    if media == "jdpl":
        return "jdpl_1878_1883" if annee <= 1883 else f"jdpl_{annee}"
    if media == "excelsior":
        return "excelsior_1910_1914"
    return f"{media}_{annee}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="arbre de .jsonl à lire")
    ap.add_argument("--dest", required=True, help="racine de sortie (…/structure_texte)")
    ap.add_argument("--index", required=True)
    a = ap.parse_args()
    src, dest = Path(a.src), Path(a.dest)

    numeros = defaultdict(dict)  # issueId -> {id: ligne}
    for f in sorted(src.rglob("*.jsonl")):
        if dest in f.parents:
            continue
        for l in f.open("rb"):
            if not l.strip():
                continue
            d = json.loads(l)
            iss = d.get("issueId") or d["id"].rsplit("-i", 1)[0]
            numeros[iss][d["id"]] = l if l.endswith(b"\n") else l + b"\n"

    lignes = []
    for iss in sorted(numeros):
        items = numeros[iss]
        media, y, mo, j, ed = iss.split("-")[:5]
        annee = int(y)
        arks, folios, folios_items = set(), set(), set()
        cnt = defaultdict(int)
        mots = 0
        for l in items.values():
            d = json.loads(l)
            t = (d.get("text") or {})
            cnt[t.get("itemType") if t.get("itemType") in ("ar", "ad", "tb") else "autre"] += 1
            mots += int(t.get("contentLength") or 0)
            for p in (d.get("facsimile") or {}).get("pages") or []:
                m = RE_IIIF.search(((p.get("iiif") or {}).get("manifestUrl")) or "")
                if m:
                    arks.add(m.group(1))
                    folios_items.add(int(m.group(2)))
        ark = sorted(arks)[0] if len(arks) == 1 else "|".join(sorted(arks))
        rel = Path(media) / y / f"{iss}.jsonl"
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(str(out) + ".tmp", "wb") as fo:
            fo.writelines(items[k] for k in sorted(items))
        os.replace(str(out) + ".tmp", out)
        tc = TITRE_CORPUS.get(media, "")
        lignes.append(dict(
            issueId=iss, media=media, titre_corpus=tc, titre_dans_corpus=int(bool(tc)),
            periode_memoire=int(1870 <= annee <= 1914), tranche=tranche(media, annee),
            date=f"{y}-{mo}-{j}", annee=annee, edition=ed, ark=ark, n_arks=len(arks),
            folio_max=max(folios_items) if folios_items else 0, n_folios_avec_items=len(folios_items),
            n_items=len(items), n_ar=cnt["ar"], n_ad=cnt["ad"], n_tb=cnt["tb"], n_autre=cnt["autre"],
            mots_impresso=mots,
            numero_id=f"{media}_{y}{mo}{j}{'' if ed == 'a' else '_' + ed}_{ark}",
            fichier=str(Path("impresso/structure_texte") / rel)))

    with open(a.index, "w", newline="") as fo:
        w = csv.DictWriter(fo, list(lignes[0].keys()))
        w.writeheader()
        w.writerows(lignes)
    pages = sum(r["folio_max"] for r in lignes)
    print(f"numéros={len(lignes)} pages(folio_max)={pages} items={sum(r['n_items'] for r in lignes)} "
          f"multi-ark={sum(r['n_arks'] != 1 for r in lignes)}")


if __name__ == "__main__":
    main()
