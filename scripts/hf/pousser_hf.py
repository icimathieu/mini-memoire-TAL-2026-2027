"""Pousse les données dérivées du mini-mémoire vers le dataset HF privé icimathieu/structuration-gt-tal-enc-2026.

L'OCR PERO brut (`ocr_pero/`) y est déjà, poussé depuis rog par la campagne A (`collecte/campagne_A/hf_backup_gt.py`).
Ce script ajoute, en archives .tar.zst par (titre, année) comme le reste du dataset :
  impresso/structure_texte/<media>/<année>.tar.zst   vérité Impresso du cas A, 1 .jsonl par numéro (items inchangés)
  impresso/echantillon_112.tar.zst                   échantillon 1870-1914 (cas B, texte masqué) : echantillon.csv + items/
  impresso/index_cas_A.csv, impresso/expertise/*     en clair
  gt/<corpus>/<media>/<année>.tar.zst                vérité de terrain construite : <issueId>.lignes.jsonl + .articles.jsonl
  gt/<corpus>/numeros.csv, gt/dims_max.tsv           en clair
Un commit par préfixe (impresso, gt). Idempotent : HF ne recrée pas un fichier identique.

Usage : uv run python scripts/hf/pousser_hf.py [--quoi impresso gt] [--dry-run]
Token : ~/.cache/huggingface/token.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

from huggingface_hub import HfApi

REPO = "icimathieu/structuration-gt-tal-enc-2026"
DATA = Path(__file__).resolve().parents[2] / "data"
STAGING = DATA / "_hf_staging"
ZSTD = shutil.which("zstd") or "/opt/homebrew/bin/zstd"


def tar_zst(src_dir: Path, membres: list[str], dest: Path) -> None:
    """Archive `membres` (relatifs à src_dir) en .tar.zst ; ordre trié, sans métadonnées macOS."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    env = dict(os.environ, COPYFILE_DISABLE="1")
    tar = subprocess.Popen(["tar", "-cf", "-", "-C", str(src_dir), *sorted(membres)], stdout=subprocess.PIPE, env=env)
    with open(tmp, "wb") as out:
        subprocess.run([ZSTD, "-q", "-19", "-T0", "-c"], stdin=tar.stdout, stdout=out, check=True)
    if tar.wait() != 0:
        raise SystemExit(f"tar a échoué pour {dest}")
    tmp.replace(dest)


def par_titre_annee(racine: Path, dest: Path) -> int:
    """racine/<media>/<année>/... → dest/<media>/<année>.tar.zst (contenant <année>/...)."""
    n = 0
    for media in sorted(p for p in racine.iterdir() if p.is_dir()):
        for annee in sorted(p for p in media.iterdir() if p.is_dir()):
            tar_zst(media, [annee.name], dest / media.name / f"{annee.name}.tar.zst")
            n += 1
    return n


def preparer_impresso() -> Path:
    d = STAGING / "impresso"
    shutil.rmtree(d, ignore_errors=True)
    n = par_titre_annee(DATA / "impresso" / "structure_texte", d / "structure_texte")
    tar_zst(DATA / "impresso", ["echantillon_112"], d / "echantillon_112.tar.zst")
    shutil.copy2(DATA / "impresso" / "index_cas_A.csv", d / "index_cas_A.csv")
    shutil.copytree(DATA / "impresso" / "expertise", d / "expertise")
    print(f"impresso : {n} archives (titre, année) + échantillon + index + expertise")
    return d


def preparer_gt() -> Path:
    d = STAGING / "gt"
    shutil.rmtree(d, ignore_errors=True)
    for corpus in ("campagne_A", "echantillon_112"):
        src = DATA / "gt" / corpus
        if not (src / "numeros.csv").exists():
            raise SystemExit(f"{src}/numeros.csv absent : lancer construire_gt.py --corpus {corpus} en entier d'abord")
        n = par_titre_annee(src, d / corpus)
        for nom in ("numeros.csv", "bilan.csv"):
            if (src / nom).exists():
                shutil.copy2(src / nom, d / corpus / nom)
        print(f"gt/{corpus} : {n} archives")
    shutil.copy2(DATA / "gt" / "dims_max.tsv", d / "dims_max.tsv")
    return d


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quoi", nargs="+", default=["impresso", "gt"], choices=["impresso", "gt"])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    api = HfApi()
    for quoi in args.quoi:
        d = preparer_impresso() if quoi == "impresso" else preparer_gt()
        taille = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        print(f"{quoi} : {sum(1 for f in d.rglob('*') if f.is_file())} fichiers, {taille / 1e6:.1f} Mo")
        if args.dry_run:
            continue
        api.upload_folder(repo_id=REPO, repo_type="dataset", folder_path=str(d), path_in_repo=quoi,
                          commit_message=f"{quoi}/ : dépôt depuis le Mac (pousser_hf.py)")
        # contrôle : chaque fichier local est bien sur HF avec la même taille
        distant = {f.path: f.size for f in api.list_repo_tree(REPO, repo_type="dataset", path_in_repo=quoi, recursive=True)
                   if hasattr(f, "size")}
        manquants = [f for f in d.rglob("*") if f.is_file()
                     and distant.get(f"{quoi}/{f.relative_to(d).as_posix()}") != f.stat().st_size]
        print(f"{quoi} : vérifié, {len(manquants)} fichier(s) absent(s) ou de taille différente")
        if manquants:
            for f in manquants[:10]:
                print("  ", f)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
