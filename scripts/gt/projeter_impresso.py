"""Projette la segmentation en articles d'Impresso sur les lignes d'un OCR PERO.

Principe : l'alignement est GÉOMÉTRIQUE, pas textuel. Impresso donne pour chaque
item (article, pub, tableau) des rectangles `regionCoordinates` [x, y, w, h] en
pixels de l'image NATIVE de Gallica ; PERO donne pour chaque ligne une `bbox`
[x0, y0, x1, y1] en pixels de NOTRE image (réduite à 2864 px de côté long).
On ramène les lignes PERO dans le repère natif et on attribue chaque ligne à
l'item qui en recouvre la plus grande part. Les écarts d'OCR entre PERO et
Impresso n'interviennent donc pas dans l'étiquetage.

Le texte Impresso (souvent masqué, `[REDACTED]`) ne sert qu'au CONTRÔLE : le
`snippet` (150 premiers caractères, toujours présent) est comparé au début du
texte PERO reconstitué de l'article.

Sorties (dans --out) :
  <numero>.lignes.jsonl   1 ligne PERO par enregistrement, avec `item_id`, `item_type`
  <numero>.articles.jsonl 1 item Impresso par enregistrement : texte PERO, nb lignes, similarité au snippet
  <numero>.resume.json    taux de couverture et de concordance

Usage :
  uv run python src/projeter_impresso.py --impresso items.jsonl --ocr-dir <dossier fNN.json> \
      --issue lematin-1900-03-01-a --out sorties/ [--dims dims.json] [--overlay images/]
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

SEUIL_RECOUVREMENT = 0.5  # part minimale de l'aire d'une ligne dans un item pour l'y attribuer
UA = "Mozilla/5.0 (recherche universitaire)"


def dims_natives(service: str, cache: dict) -> tuple[int, int]:
    """(largeur, hauteur) de l'image native, lues dans info.json IIIF (avec cache)."""
    if service not in cache:
        req = urllib.request.Request(f"{service}/info.json", headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            info = json.load(r)
        cache[service] = [info["width"], info["height"]]
        time.sleep(1)
    w, h = cache[service]
    return w, h


def charger_items(path: Path, issue: str) -> list[dict]:
    items = []
    with open(path, encoding="utf-8") as f:
        for l in f:
            a = json.loads(l)
            if a.get("issueId") == issue:
                items.append(a)
    return items


def norm(s: str) -> str:
    s = s.replace("-\n", "").replace("\n", " ")
    s = re.sub(r"[^\w]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def similarite_debut(snippet: str, texte: str) -> float:
    """Similarité (0-1) entre le snippet Impresso et le début du texte PERO de même longueur."""
    a = norm(snippet)
    b = norm(texte)[: int(len(a) * 1.15) + 5]
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def aire_inter(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--impresso", required=True, type=Path, help="JSONL d'items Impresso (au moins le numéro visé)")
    ap.add_argument("--ocr-dir", required=True, type=Path, help="dossier des fNN.json PERO du numéro")
    ap.add_argument("--issue", required=True, help="issueId Impresso, ex. lematin-1900-03-01-a")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--dims", type=Path, default=None, help="cache JSON des dimensions natives (info.json)")
    ap.add_argument("--overlay", type=Path, default=None, help="dossier des images page_NNNN.jpg : dessine les lignes étiquetées")
    args = ap.parse_args()

    cache = json.loads(args.dims.read_text()) if args.dims and args.dims.exists() else {}
    items = charger_items(args.impresso, args.issue)
    if not items:
        raise SystemExit(f"aucun item pour {args.issue}")

    # rectangles natifs par page : folio -> [(item_id, (x0,y0,x1,y1), rang de la région dans l'item)]
    # Le rang sert d'ordre de lecture intra-article : celui de PERO (colonnes) place parfois
    # le titre après le corps ; celui des régions Impresso suit l'article.
    rects: dict[int, list] = defaultdict(list)
    service_page: dict[int, str] = {}
    for a in items:
        k = 0
        for p in a["facsimile"]["pages"]:
            service_page[p["number"]] = p["iiif"]["manifestUrl"].removesuffix("/info.json")
            for x, y, w, h in p.get("regionCoordinates") or []:
                rects[p["number"]].append((a["id"], (x, y, x + w, y + h), k))
                k += 1
    meta = {a["id"]: a for a in items}

    args.out.mkdir(parents=True, exist_ok=True)
    lignes_out, par_item = [], defaultdict(list)
    for fj in sorted(args.ocr_dir.glob("f*.json"), key=lambda p: int(p.stem[1:])):
        page = json.loads(fj.read_text())
        folio = page["folio"]
        if folio not in service_page:
            continue
        wn, hn = dims_natives(service_page[folio], cache)
        sx = wn / page["image_dimensions"]["width"]
        sy = hn / page["image_dimensions"]["height"]
        regions = sorted(page["regions"], key=lambda r: (r.get("reading_order") is None, r.get("reading_order") or 0))
        rang = 0
        for r in regions:
            for li in r["lines"]:
                x0, y0, x1, y1 = li["bbox"]
                b = (x0 * sx, y0 * sy, x1 * sx, y1 * sy)
                aire = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
                cumul = defaultdict(float)
                meilleure = {}  # item -> (recouvrement, rang de région)
                for iid, rr, k in rects[folio]:
                    ai = aire_inter(b, rr)
                    cumul[iid] += ai
                    if ai > meilleure.get(iid, (0.0, 0))[0]:
                        meilleure[iid] = (ai, k)
                iid, part = max(cumul.items(), key=lambda kv: kv[1], default=(None, 0.0))
                part /= aire
                if part < SEUIL_RECOUVREMENT:
                    iid = None
                rec = {
                    "folio": folio, "rang": rang, "line_id": li["id"], "zone": r.get("zone"),
                    "bbox": li["bbox"], "texte": li["transcription"], "confiance": li.get("confidence"),
                    "item_id": iid, "item_type": meta[iid]["text"].get("itemType") if iid else None,
                    "recouvrement": round(part, 3),
                    "region_impresso": meilleure[iid][1] if iid else None,
                }
                lignes_out.append(rec)
                if iid:
                    par_item[iid].append(rec)
                rang += 1

    articles = []
    for a in items:
        ls = sorted(par_item.get(a["id"], []), key=lambda l: (l["region_impresso"], l["folio"], l["rang"]))
        texte = "\n".join(l["texte"] for l in ls)
        snip = a["text"].get("snippet") or ""
        articles.append({
            "item_id": a["id"], "item_type": a["text"].get("itemType"),
            "pages": [p["number"] for p in a["facsimile"]["pages"]],
            "n_regions": sum(len(p.get("regionCoordinates") or []) for p in a["facsimile"]["pages"]),
            "mots_impresso": a["text"].get("contentLength"),
            "n_lignes_pero": len(ls), "mots_pero": len(texte.split()),
            "sim_snippet": round(similarite_debut(snip, texte), 3) if snip else None,
            "snippet": snip, "texte_pero": texte,
        })

    n = len(lignes_out)
    n_att = sum(1 for l in lignes_out if l["item_id"])
    ar = [x for x in articles if x["item_type"] == "ar"]
    sims = sorted(x["sim_snippet"] for x in ar if x["sim_snippet"] is not None)
    resume = {
        "issue": args.issue, "lignes_pero": n, "lignes_attribuees": n_att,
        "part_attribuee": round(n_att / n, 3) if n else None,
        "items": len(items), "items_sans_ligne": sum(1 for x in articles if x["n_lignes_pero"] == 0),
        "articles": len(ar),
        "sim_snippet_mediane": sims[len(sims) // 2] if sims else None,
        "articles_sim_ge_0_8": sum(1 for s in sims if s >= 0.8),
        "articles_sim_lt_0_5": sum(1 for s in sims if s < 0.5),
        "ratio_mots_pero_sur_impresso_articles": round(
            sum(x["mots_pero"] for x in ar) / max(1, sum(x["mots_impresso"] or 0 for x in ar)), 3),
    }
    stem = args.issue
    with open(args.out / f"{stem}.lignes.jsonl", "w", encoding="utf-8") as f:
        for l in lignes_out:
            f.write(json.dumps(l, ensure_ascii=False) + "\n")
    with open(args.out / f"{stem}.articles.jsonl", "w", encoding="utf-8") as f:
        for x in articles:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    (args.out / f"{stem}.resume.json").write_text(json.dumps(resume, ensure_ascii=False, indent=1))
    if args.dims:
        args.dims.write_text(json.dumps(cache))
    print(json.dumps(resume, ensure_ascii=False, indent=1))

    if args.overlay:
        dessiner(args.overlay, lignes_out, args.out, stem)
    return 0


def dessiner(img_dir: Path, lignes: list[dict], out: Path, stem: str) -> None:
    import colorsys
    from PIL import Image, ImageDraw

    ids = sorted({l["item_id"] for l in lignes if l["item_id"]})
    couleur = {}
    for i, iid in enumerate(ids):
        r, g, b = colorsys.hsv_to_rgb((i * 0.381966) % 1, 0.9, 0.85)
        couleur[iid] = (int(r * 255), int(g * 255), int(b * 255))
    par_folio = defaultdict(list)
    for l in lignes:
        par_folio[l["folio"]].append(l)
    for folio, ls in par_folio.items():
        f = img_dir / f"page_{folio:04d}.jpg"
        if not f.exists():
            continue
        im = Image.open(f).convert("RGBA")
        ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        for l in ls:
            c = couleur.get(l["item_id"], (0, 0, 0))
            a = 90 if l["item_id"] else 160
            d.rectangle(l["bbox"], fill=c + (a,), outline=c + (255,))
        Image.alpha_composite(im, ov).convert("RGB").save(out / f"{stem}.f{folio}.overlay.jpg", quality=80)


if __name__ == "__main__":
    raise SystemExit(main())
