"""Réduit les images `max` d'openapi.bnf.fr à 2864 px de côté long (format du corpus océrisé).

images_max/<titre>/<numero_id>/page_NNNN.jpg  ->  images/<titre>/<numero_id>/page_NNNN.jpg
Idempotent (saute les sorties existantes). Dépendance : Pillow.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

COTE = 2864


def main() -> int:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    n = 0
    for f in sorted(src.rglob("page_*.jpg")):
        out = dst / f.relative_to(src)
        if out.exists() and out.stat().st_size > 0:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        im = Image.open(f)
        w, h = im.size
        k = COTE / max(w, h)
        if k < 1:
            im = im.resize((round(w * k), round(h * k)), Image.LANCZOS)
        tmp = out.with_suffix(".tmp.jpg")
        im.save(tmp, quality=92)
        tmp.rename(out)
        n += 1
    print(f"{n} image(s) réduite(s) -> {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
