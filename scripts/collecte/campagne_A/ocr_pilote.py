#!/usr/bin/env python3
"""Pilote de l'OCR PERO de la campagne A, sur rog (GPU), mcbook et le Mac (CPU), sans toucher au code OCR de prod.

Appelle `ocr_mass_folders.py` (md5 = référence du Mac) sur des racines de travail ne contenant QUE des numéros
complets (liens symboliques), pour garder la main sur l'ordre et le partage :
  - rog : d'abord SA part (ocr_rog_propre.tsv, numéros scrapés et promus sur rog), par lots ; ensuite la part
    partagée (ocr_partage.tsv = excelsior, scrapé sur chauffage) en partant de la FIN ;
  - mcbook : la part partagée en partant du DÉBUT ; le Mac (appoint, lancé à la main) : en partant du MILIEU
    (clé `depart` : debut | milieu | fin), pour ne croiser les autres qu'au bout de plusieurs jours.
  Chacun saute ce que les autres ont fini (.done) ou réservé (ocr/_en_cours/<numero_id>.<machine>, < 6 h) :
  vol de travail, au pire un numéro fait deux fois au point de rencontre.
Images de la part partagée : tirées du démon rsync de chauffage (lecture seule), numéro complet seulement.
Résultats des machines CPU : poussés dans ocr/ de rog (démon rsync de rog, module tal_A_ocr) → tout finit sur rog.

Garde-fous « sans trop de pression » : 1 processus OCR, threads bornés, nice 10 ; PAUSE / PAUSE_UNTIL (epoch) ;
rog : pas de nouveau lot si le GPU est >= 84 °C ; mcbook : pas de nouveau numéro si la pression thermique
macOS est >= `seuil_thermique` (défaut 2), ni sur batterie ; `arret_batterie: true` (Mac) coupe aussi l'OCR en
cours dès le débranchement (reprise à la page près : ocr_mass_folders saute les pages déjà écrites).
Fin : state/DONE_OCR_<machine>.
Python standard seulement. Usage : ocr_pilote.py <campagne_ocr.json>
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

C = json.loads(Path(sys.argv[1]).read_text())
ROLE = C["role"]                      # "rog" | "mcbook" | "mac"
ROOT = Path(C["root"])
OCR_DIR = ROOT / "ocr"
STATE = ROOT / "state"
EN_COURS = OCR_DIR / "_en_cours"
LOG = STATE / f"pilote_{ROLE}.log"
CHAUFFAGE = C["chauffage_rsync"]      # rsync://<ip_chauffage>:8733/tal_img
ROG_OCR = C.get("rog_rsync_ocr")      # rsync://<ip_rog>:8731/tal_A_ocr (machines CPU seulement)
SEUIL_THERMIQUE = int(C.get("seuil_thermique", 2))   # niveaux macOS : 0 nominal, 1 modéré, 2 fort, 3 critique
ARRET_BATTERIE = bool(C.get("arret_batterie", False))
DEPART = C.get("depart", "fin" if ROLE == "rog" else "debut")
LOT_PROPRE = 20
CLAIM_TTL = 6 * 3600
for d in (STATE, EN_COURS, ROOT / "images_partage", ROOT / "work"):
    d.mkdir(parents=True, exist_ok=True)


def log(*m):
    with open(LOG, "a") as f:
        f.write(time.strftime("%FT%TZ ", time.gmtime()) + " ".join(str(x) for x in m) + "\n")


def lire_tsv(p):
    return [l.rstrip("\n").split("\t") for l in open(p) if l.strip()]


META = {i["numero_id"]: i for i in json.loads((ROOT / "commun/meta.json").read_text())["items"]}
PROPRE = lire_tsv(ROOT / "commun/ocr_rog_propre.tsv") if ROLE == "rog" else []
PARTAGE = lire_tsv(ROOT / "commun/ocr_partage.tsv")
if DEPART == "fin":
    PARTAGE = PARTAGE[::-1]
elif DEPART == "milieu":
    PARTAGE = PARTAGE[len(PARTAGE) // 2:] + PARTAGE[:len(PARTAGE) // 2]


def out_dir(rev, nid):
    return OCR_DIR / rev / str(META[nid]["year"]) / nid


def fait(rev, nid):
    return (out_dir(rev, nid) / ".done").exists()


def en_pause():
    if (STATE / "PAUSE").exists():
        return "PAUSE"
    pu = STATE / "PAUSE_UNTIL"
    if pu.exists():
        try:
            if time.time() < float(pu.read_text().split()[0]):
                return "PAUSE_UNTIL"
        except ValueError:
            pass
    if ROLE == "rog":
        try:
            t = int(subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True, timeout=20).stdout.split()[0])
            if t >= 84:
                return f"GPU {t} °C"
        except Exception:
            pass
    else:
        try:
            out = subprocess.run(["notifyutil", "-g", "com.apple.system.thermalpressurelevel"],
                                 capture_output=True, text=True, timeout=20).stdout.split()
            if int(out[-1]) >= SEUIL_THERMIQUE:
                return f"pression thermique {out[-1]}"
        except Exception:
            pass
        if sur_batterie():
            return "sur batterie"
    return None


def sur_batterie():
    try:
        return "AC Power" not in subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True,
                                                timeout=20).stdout
    except Exception:
        return False


def rsync(*args, timeout=3600):
    r = subprocess.run(["rsync", *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


_cache = {"t": 0, "chauffage": set(), "ailleurs": set(), "reserves": {}}


def rafraichir(force=False):
    """Toutes les 10 min : numéros promus sur chauffage ; (machines CPU) numéros finis/réservés côté rog."""
    if not force and time.time() - _cache["t"] < 600:
        return
    _cache["t"] = time.time()
    rc, out, err = rsync("--list-only", f"{CHAUFFAGE}/excelsior/", timeout=300)
    if rc == 0:
        _cache["chauffage"] = {l.split()[-1] for l in out.splitlines()
                               if l.startswith("d") and not l.split()[-1].startswith(".")}
    else:
        log("chauffage injoignable", rc, err.strip()[:200])
    if ROLE != "rog" and ROG_OCR:
        rc, out, err = rsync("-r", "--list-only", "--include=*/", "--include=.done", "--include=_en_cours/*",
                             "--exclude=*", f"{ROG_OCR}/", timeout=600)
        if rc == 0:
            ail, res = set(), {}
            for l in out.splitlines():
                p = l.split()[-1]
                if p.endswith("/.done"):
                    ail.add(p.split("/")[-2])
                elif p.startswith("_en_cours/") and not l.startswith("d"):
                    nid, mach = p.split("/", 1)[1].rsplit(".", 1)
                    res[nid] = mach
            _cache["ailleurs"], _cache["reserves"] = ail, res
        else:
            log("rog injoignable", rc, err.strip()[:200])


def reserve_par_autre(nid):
    if ROLE == "rog":
        return any(p.suffix != ".rog" and time.time() - p.stat().st_mtime < CLAIM_TTL
                   for p in EN_COURS.glob(f"{nid}.*"))
    return _cache["reserves"].get(nid, ROLE) != ROLE or nid in _cache["ailleurs"]


def reserver(nid):
    (EN_COURS / f"{nid}.{ROLE}").write_text(time.strftime("%FT%TZ", time.gmtime()))
    if ROLE != "rog" and ROG_OCR:
        rsync("-a", str(EN_COURS / f"{nid}.{ROLE}"), f"{ROG_OCR}/_en_cours/", timeout=120)


def liberer(nid):
    (EN_COURS / f"{nid}.{ROLE}").unlink(missing_ok=True)


def tirer(rev, nid, total):
    """Copie un numéro promu depuis chauffage ; ne l'expose dans images_partage/ qu'entier."""
    final = ROOT / "images_partage" / rev / nid
    if final.is_dir() and len(list(final.glob("page_*.jpg"))) == total:
        return final
    tmp = ROOT / "images_partage" / ".tmp" / nid
    tmp.mkdir(parents=True, exist_ok=True)
    rc, _, err = rsync("-a", "--partial", f"{CHAUFFAGE}/{rev}/{nid}/", f"{tmp}/", timeout=1800)
    if rc != 0 or len(list(tmp.glob("page_*.jpg"))) != total:
        log("tirage incomplet", nid, rc, err.strip()[:200])
        return None
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)
    return final


def ocr(unites):
    """unites = [(rev, nid, dossier_images)] → un appel à ocr_mass_folders sur une racine de liens."""
    work = ROOT / "work" / ROLE
    shutil.rmtree(work, ignore_errors=True)
    for rev, nid, d in unites:
        (work / rev).mkdir(parents=True, exist_ok=True)
        os.symlink(d, work / rev / nid)
    env = dict(os.environ, OMP_NUM_THREADS=str(C["threads"]), MKL_NUM_THREADS=str(C["threads"]),
               PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    cmd = ["nice", "-n", "10", C["ocr_python"], "-u", C["ocr_script"], "--layout", "revues", "--root", str(work),
           "--out-root", str(OCR_DIR), "--config", C["config"], "--text-zones", "all",
           "--meta-json", str(ROOT / "commun/meta.json")]
    t0 = time.time()
    with open(STATE / f"ocr_{ROLE}.log", "a") as f:
        proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, env=env)
        while True:
            try:
                rc = proc.wait(timeout=30)
                break
            except subprocess.TimeoutExpired:
                pass
            if ARRET_BATTERIE and sur_batterie():
                proc.terminate()
                try:
                    rc = proc.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    rc = proc.wait()
                _interrompu["v"] = True
                log("débranché : OCR interrompu (reprise à la page près)")
                break
    shutil.rmtree(work, ignore_errors=True)
    ok = [nid for rev, nid, _ in unites if fait(rev, nid)]
    pages = sum(int(META[n]["pages_total"]) for n in ok)
    log(f"ocr rc={rc} unités={len(unites)} finies={len(ok)} pages={pages} {time.time() - t0:.0f}s"
        + (f" ({(time.time() - t0) / max(pages, 1):.1f} s/p)" if pages else ""))
    return ok


def pousser_resultats():
    """machine CPU → rog : pousse chaque numéro fini, puis efface sa réservation (chez soi et chez rog)."""
    if ROLE == "rog" or not ROG_OCR:
        return
    # openrsync (macOS) : pas de -R ni de --mkpath → on pousse l'arbre <revue>/ entier (rsync ne renvoie que le neuf)
    a_pousser = [d.parent for d in OCR_DIR.glob("*/*/*/.done") if not (d.parent / ".pousse").exists()]
    if not a_pousser:
        return
    for rev in sorted({d.relative_to(OCR_DIR).parts[0] for d in a_pousser}):
        rc, _, err = rsync("-a", "--exclude=.pousse", str(OCR_DIR / rev), f"{ROG_OCR}/", timeout=1800)
        if rc != 0:
            log("poussée vers rog échouée", rev, rc, err.strip()[:200])
            return
    for d in a_pousser:
        (d / ".pousse").write_text(time.strftime("%FT%TZ", time.gmtime()))
        liberer(d.name)
    rsync("-a", "--delete", f"--include=*.{ROLE}", "--exclude=*", f"{EN_COURS}/", f"{ROG_OCR}/_en_cours/", timeout=120)
    log(f"poussés vers rog : {len(a_pousser)} numéro(s)")


echecs = {}
_interrompu = {"v": False}   # OCR coupé au débranchement : ce n'est pas un échec


def echec(nid):
    if _interrompu["v"]:
        _interrompu["v"] = False
        return
    echecs[nid] = echecs.get(nid, 0) + 1


def candidat_partage():
    rafraichir()
    for rev, nid, total in PARTAGE:
        if fait(rev, nid) or echecs.get(nid, 0) >= 3 or reserve_par_autre(nid):
            continue
        if nid not in _cache["chauffage"] and not (ROOT / "images_partage" / rev / nid).is_dir():
            continue
        return rev, nid, int(total)
    return None


def main():
    log(f"=== démarrage pilote {ROLE} pid={os.getpid()}")
    vide_depuis = None
    while True:
        (STATE / f"pilote_{ROLE}.heartbeat").write_text(str(time.time()))
        pousser_resultats()
        p = en_pause()
        if p:
            log("pause :", p)
            time.sleep(300)
            continue
        if ROLE == "rog":
            prets = [(r, n, ROOT / "images" / r / n) for r, n, _ in PROPRE
                     if not fait(r, n) and echecs.get(n, 0) < 3 and (ROOT / "images" / r / n).is_dir()]
            if prets:
                lot = prets[:LOT_PROPRE]
                ok = set(ocr(lot))
                for _, n, _ in lot:
                    if n not in ok:
                        echecs[n] = echecs.get(n, 0) + 1   # rog : jamais interrompu
                continue
        c = candidat_partage()
        if c:
            rev, nid, total = c
            reserver(nid)
            d = tirer(rev, nid, total)
            if d is None:
                echecs[nid] = echecs.get(nid, 0) + 1
                liberer(nid)
                continue
            if not ocr([(rev, nid, d)]):
                echec(nid)
            liberer(nid)
            vide_depuis = None
            continue
        # rien à faire : fini, ou en attente du scraping / de l'autre machine
        rafraichir(force=True)
        if candidat_partage():  # la liste vient d'être rafraîchie : un numéro a pu arriver
            continue
        reste_propre = [n for r, n, _ in PROPRE if not fait(r, n) and echecs.get(n, 0) < 3]
        reste_partage = [n for r, n, _ in PARTAGE if not fait(r, n) and echecs.get(n, 0) < 3
                         and n not in _cache["ailleurs"]]
        if not reste_propre and not reste_partage:
            (STATE / f"DONE_OCR_{ROLE}").write_text(time.strftime("%FT%TZ", time.gmtime()))
            log(f"=== DONE_OCR_{ROLE} ; échecs : {sorted(n for n, k in echecs.items() if k >= 3)}")
            pousser_resultats()
            return
        vide_depuis = vide_depuis or time.time()
        log(f"en attente : propre={len(reste_propre)} partagé={len(reste_partage)} (scraping ou autre machine)")
        time.sleep(600)


if __name__ == "__main__":
    main()
