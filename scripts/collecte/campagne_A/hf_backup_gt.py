#!/usr/bin/env python3
"""Sauvegarde HF de l'OCR PERO de la vérité de terrain (mini-mémoire TAL), depuis rog.

Dataset PRIVÉ icimathieu/structuration-gt-tal-enc-2026 (distinct du corpus du mémoire, corpus-memoire-ocr) :

    ocr_pero/campagne_A/<titre>/<année>.tar.zst      (titre, année) COMPLÈTE, poussée une fois, jamais réécrite
    ocr_pero/campagne_A/_in_progress.tar.zst         années incomplètes, réécrite à chaque run (filet)
    ocr_pero/echantillon_112/<titre>.tar.zst         échantillon du 27/11 (112 numéros, 494 p.), une fois

Complétude : dénominateur = commun/meta.json (3 743 numéros, jamais les fichiers présents) ; numérateur = `.done`
sur disque. Un `.done` ne compte que s'il est arrivé (ctime) il y a plus de 2 h : les numéros de mcbook arrivent
par rsync, qui pose `.done` AVANT les fNN.json (tri : '.' < 'f'). 1 commit par titre (limite HF 128 commits/h),
ledger state/hf_uploaded.txt, retry sur 429. Résumé dans state/hf_backup_summary.txt, lu par le digest de 9h.
Token : ~/.cache/huggingface/token. Usage : hf_backup_gt.py [--dry-run]
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from huggingface_hub import HfApi, create_repo
from huggingface_hub.utils import HfHubHTTPError

R = Path("/data/corpus_memoire/2026_structuration_gt_A")
OCR = R / "ocr"
STATE = R / "state"
META = R / "commun/meta.json"
ECH = Path("/data/corpus_memoire/2026_structuration_gt/ocr")
N_ECH = 112
REPO = "icimathieu/structuration-gt-tal-enc-2026"
PREFIX = "ocr_pero"
LEDGER = STATE / "hf_uploaded.txt"
SUMMARY = STATE / "hf_backup_summary.txt"
TMP = Path("/home/mathi/.cache/hfbackup_gt")
AGE_MIN_DONE = 2 * 3600
IN_PROGRESS_MAX_MB = 3000
DRY = "--dry-run" in sys.argv

api = HfApi()


def avec_retry(f, *a, **k):
    for essai in range(4):
        try:
            return f(*a, **k)
        except HfHubHTTPError as e:
            code = getattr(e.response, "status_code", None)
            if code == 429 and essai < 3:
                print(f"[429] attente 15 min (essai {essai + 1})", flush=True)
                time.sleep(900)
                continue
            raise


def tar_zst(base: Path, membres: list[str], dst: Path) -> float:
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    paths = " ".join(f"'{m}'" for m in membres)
    subprocess.run(f"tar -C '{base}' --exclude='_en_cours' -cf - {paths} | zstd -12 -T2 -q -o '{dst}'",
                   shell=True, check=True)
    return dst.stat().st_size / 1048576


def groupes_campagne_A():
    items = json.loads(META.read_text())["items"]
    attendu: dict[tuple[str, str], set[str]] = {}
    ou: dict[str, tuple[str, str]] = {}
    for it in items:
        cle = (it["revue"], str(it["year"]))
        attendu.setdefault(cle, set()).add(it["numero_id"])
        ou[it["numero_id"]] = cle
    maintenant = time.time()
    fini: dict[tuple[str, str], set[str]] = {}
    for d in OCR.glob("*/*/*/.done"):
        nid, annee, revue = d.parent.name, d.parent.parent.name, d.parent.parent.parent.name
        if nid in ou and ou[nid] != (revue, annee):  # garde anti-dérive (règle d'année ≠ meta.json)
            raise SystemExit(f"[FATAL] {revue}/{annee}/{nid} rangé hors de {ou[nid]} : règle d'année divergente")
        if maintenant - d.stat().st_ctime >= AGE_MIN_DONE:
            fini.setdefault((revue, annee), set()).add(nid)
    completes = [c for c, nids in sorted(attendu.items()) if fini.get(c, set()) >= nids]
    partielles = [c for c in sorted(attendu) if c not in completes and (OCR / c[0] / c[1]).is_dir()]
    return completes, partielles


def main() -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    ledger = set(LEDGER.read_text().split()) if LEDGER.exists() else set()
    if not DRY:
        create_repo(REPO, repo_type="dataset", private=True, exist_ok=True)

    completes, partielles = groupes_campagne_A()
    par_titre: dict[str, list[str]] = {}
    for revue, annee in completes:
        if f"campagne_A/{revue}/{annee}" not in ledger:
            par_titre.setdefault(revue, []).append(annee)

    n_new, mb_new = 0, 0.0
    for revue, annees in sorted(par_titre.items()):
        stage = TMP / "stage" / revue
        subprocess.run(["rm", "-rf", str(stage)], check=False)
        for annee in annees:
            mb = tar_zst(OCR, [f"{revue}/{annee}"], stage / f"{annee}.tar.zst")
            mb_new += mb
            print(f"[TAR] campagne_A/{revue}/{annee}.tar.zst {mb:.1f} Mo", flush=True)
        if DRY:
            print(f"[DRY] aurait poussé {PREFIX}/campagne_A/{revue} : {annees}", flush=True)
        else:
            avec_retry(api.upload_folder, folder_path=str(stage), path_in_repo=f"{PREFIX}/campagne_A/{revue}",
                       repo_id=REPO, repo_type="dataset",
                       commit_message=f"{PREFIX}/campagne_A/{revue} : {len(annees)} année(s) complète(s)")
            with LEDGER.open("a") as fh:
                fh.writelines(f"campagne_A/{revue}/{a}\n" for a in annees)
            print(f"[UP] {PREFIX}/campagne_A/{revue} : {annees}", flush=True)
        subprocess.run(["rm", "-rf", str(stage)], check=False)
        n_new += len(annees)

    # échantillon du 27/11 : une seule fois, quand les 112 numéros sont faits
    ech_note = "échantillon déjà sur HF"
    titres_ech = sorted(p.name for p in ECH.iterdir() if p.is_dir()) if ECH.is_dir() else []
    if titres_ech and not all(f"echantillon_112/{t}" in ledger for t in titres_ech):
        n_done = sum(1 for _ in ECH.glob("*/*/*/.done"))
        if n_done < N_ECH:
            ech_note = f"échantillon incomplet ({n_done}/{N_ECH}), pas poussé"
        else:
            stage = TMP / "stage_ech"
            subprocess.run(["rm", "-rf", str(stage)], check=False)
            mb = sum(tar_zst(ECH, [t], stage / f"{t}.tar.zst") for t in titres_ech)
            if not DRY:
                avec_retry(api.upload_folder, folder_path=str(stage), path_in_repo=f"{PREFIX}/echantillon_112",
                           repo_id=REPO, repo_type="dataset",
                           commit_message=f"{PREFIX}/echantillon_112 : {len(titres_ech)} titres, {N_ECH} numéros")
                with LEDGER.open("a") as fh:
                    fh.writelines(f"echantillon_112/{t}\n" for t in titres_ech)
            subprocess.run(["rm", "-rf", str(stage)], check=False)
            ech_note = f"échantillon poussé ({mb:.0f} Mo)" + (" [DRY]" if DRY else "")
            print(f"[{'DRY' if DRY else 'UP'}] {PREFIX}/echantillon_112 : {titres_ech} {mb:.1f} Mo", flush=True)

    ip_mb, ip_note = 0.0, ""
    if partielles:
        dst = TMP / "_in_progress.tar.zst"
        ip_mb = tar_zst(OCR, [f"{r}/{a}" for r, a in partielles], dst)
        if ip_mb > IN_PROGRESS_MAX_MB:
            ip_note = f" (NON poussé : {ip_mb:.0f} Mo > {IN_PROGRESS_MAX_MB})"
        elif not DRY:
            avec_retry(api.upload_file, path_or_fileobj=str(dst), path_in_repo=f"{PREFIX}/campagne_A/_in_progress.tar.zst",
                       repo_id=REPO, repo_type="dataset",
                       commit_message=f"{PREFIX}/campagne_A/_in_progress ({len(partielles)} (titre, année) en cours)")
        dst.unlink(missing_ok=True)
        print(f"[IP] _in_progress {ip_mb:.1f} Mo, {len(partielles)} (titre, année){ip_note}", flush=True)

    n_tot = len([l for l in ledger if l.startswith("campagne_A/")]) + (0 if DRY else n_new)
    resume = (f"HF GT : +{n_new} année(s) ({mb_new:.0f} Mo), {n_tot}/29 (titre, année) archivées, "
              f"in-progress {ip_mb:.0f} Mo{ip_note}, {ech_note}" + (" [DRY-RUN]" if DRY else ""))
    if not DRY:
        SUMMARY.write_text(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}\n{resume}\n")
    print("SUMMARY:", resume, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
