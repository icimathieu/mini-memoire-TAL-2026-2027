"""Fait passer un numéro COMPLET de images_max/ (scraper, demi-résolution openapi) à images/ (entrée de l'OCR),
réduit à 2864 px de côté long (même recette que ../reduire_2864.py : LANCZOS, JPEG qualité 92).

Pourquoi : `ocr_mass_folders.py` pose `.done` sur un numéro dès qu'il a traité les images PRÉSENTES ; un numéro
vu à moitié serait marqué fini pour toujours. Et le scraper écrit ses images sans fichier temporaire. Donc un
numéro n'apparaît dans images/ qu'entier, d'un coup : réduction dans images/.tmp/<numero_id>/ puis renommage.

Complet = autant de page_*.jpg que `pages_total`, toutes intactes, la plus récente modifiée il y a > 120 s.
Une image tronquée (illisible par Pillow) est supprimée : le scraper la reprendra à sa passe suivante.
Idempotent. Usage : promouvoir.py <scrap.json> <images_max> <images>   (Pillow requis)
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

from PIL import Image

COTE = 2864
STABLE_S = 120


def main() -> int:
    scrap, src, dst = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    items = json.loads(scrap.read_text())["items"]
    n_prom = n_att = 0
    for it in items:
        rev, nid, total = it["revue"], it["numero_id"], int(it["pages_total"])
        final = dst / rev / nid
        if final.is_dir():
            continue
        d = src / rev / nid
        pages = sorted(d.glob("page_*.jpg")) if d.is_dir() else []
        if len(pages) < total or time.time() - max(p.stat().st_mtime for p in pages) < STABLE_S:
            n_att += 1
            continue
        tmp = dst / ".tmp" / nid  # hors de <revue>/ : l'OCR et rsync ne doivent jamais le voir
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        final.parent.mkdir(parents=True, exist_ok=True)
        ok = True
        for p in pages:
            try:
                with Image.open(p) as im:
                    im.load()
                    w, h = im.size
                    k = COTE / max(w, h)
                    if k < 1:
                        im = im.resize((round(w * k), round(h * k)), Image.LANCZOS)
                    im.convert("RGB").save(tmp / p.name, quality=92)
            except Exception as e:  # image tronquée : on la jette, le scraper la reprendra
                print(f"[promouvoir] illisible, supprimée : {p} ({e})", flush=True)
                p.unlink(missing_ok=True)
                ok = False
        if not ok:
            shutil.rmtree(tmp, ignore_errors=True)
            n_att += 1
            continue
        tmp.rename(final)
        n_prom += 1
    print(f"[promouvoir] {time.strftime('%FT%TZ', time.gmtime())} promus={n_prom} en_attente={n_att}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
