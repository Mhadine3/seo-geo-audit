"""CLI de la recherche de concurrents.

1. python -m src.recherche preparer --client exemple.fr --requetes "savon argan" "savon bio"
   Enregistre les requêtes ; affiche aussi les liens Google et Bing pour des captures manuelles.
2. Avec APIFY_TOKEN définie : rien à faire, Google et Bing sont interrogés par Apify à l'étape 3.
   Sinon (ou avec --captures) : ouvrir chaque lien, Ctrl+S, l'enregistrer dans le dossier indiqué.
3. python -m src.recherche fusionner --client exemple.fr
   Google et Bing par Apify (ou les pages enregistrées), Brave si BRAVE_API_KEY est définie,
   puis écrit data/resultats_<client>.csv.
4. Remplir la colonne `cercle` (niche, généraliste, hors cercle), puis lancer src.concurrents.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlencode

from ..concurrents.sites_exclus import charger, famille
from ..modeles.classifieur import domaine
from .apify import ApifyErreur
from .apify import chercher as chercher_apify
from .brave import BraveErreur, chercher
from .captures import CaptureErreur, lire
from .fusion import COLONNES, fusionner

MOTEURS = ("google", "bing")


def _lien(moteur: str, requete: str, langue: str, pays: str) -> str:
    if moteur == "google":  # pws=0 : sans personnalisation
        parametres = {"q": requete, "hl": langue, "gl": pays.lower(), "pws": 0}
        return "https://www.google.com/search?" + urlencode(parametres)
    return "https://www.bing.com/search?" + urlencode({"q": requete, "setlang": langue, "cc": pays})


def _lire_csv(chemin: Path) -> list[dict[str, str]]:
    with chemin.open(encoding="utf-8-sig", newline="") as fichier:
        return list(csv.DictReader(fichier))


def _ecrire_csv(chemin: Path, colonnes: list[str], lignes: list[dict]) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.DictWriter(fichier, colonnes)
        ecrivain.writeheader()
        ecrivain.writerows(lignes)


def _capture(dossier: Path, moteur: str, numero: str) -> Path | None:
    """google_1.html ou google_1.htm."""
    return next((c for e in ("html", "htm") if (c := dossier / f"{moteur}_{numero}.{e}").exists()), None)


def preparer(dossier: Path, requetes: list[str], langue: str, pays: str) -> int:
    requetes = list(dict.fromkeys(" ".join(r.split()) for r in requetes if r.strip()))
    if any(dossier.glob("*_*.htm*")):
        print(f"{dossier} contient déjà des pages enregistrées : les supprimer d'abord, sinon "
              "elles seraient rattachées à de mauvaises requêtes.", file=sys.stderr)
        return 1
    lignes = [{"numero": i, "requete": r, "langue": langue, "pays": pays}
              for i, r in enumerate(requetes, 1)]
    _ecrire_csv(dossier / "requetes.csv", ["numero", "requete", "langue", "pays"], lignes)
    if os.environ.get("APIFY_TOKEN", "").strip():
        print("APIFY_TOKEN définie : `fusionner` interrogera Google et Bing par Apify, aucune "
              "capture n'est nécessaire. Liens ci-dessous pour `fusionner --captures`.\n")
    print(f"Ouvrir chaque lien, puis Ctrl+S, dans le dossier {dossier.resolve()} :\n")
    for ligne in lignes:
        for moteur in MOTEURS:
            print(f"{moteur}_{ligne['numero']}.html  <-  {_lien(moteur, ligne['requete'], langue, pays)}")
    return 0


def _par_apify(requetes: list[dict[str, str]], dossier: Path, cle: str,
               moteur: str) -> list[tuple[str, str, int, str]] | None:
    """None si Apify échoue : la page enregistrée, s'il y en a une, prend le relais."""
    try:
        trouves, bruts = chercher_apify(moteur, [l["requete"] for l in requetes], cle,
                                        requetes[0]["langue"], requetes[0]["pays"])
    except ApifyErreur as erreur:
        print(f"Apify non pris en compte : {erreur}", file=sys.stderr)
        return None
    # Réponse brute gardée pour retrouver chaque rang (data/ n'est jamais versionné).
    (dossier / f"apify_{moteur}.json").write_text(
        json.dumps(bruts, ensure_ascii=False, indent=1), encoding="utf-8")
    resultats = []
    for ligne in requetes:
        urls = trouves.get(ligne["requete"])
        if urls is None:
            print(f"Apify {moteur} : aucune page pour « {ligne['requete']} »", file=sys.stderr)
            continue
        print(f"{moteur} (Apify) « {ligne['requete']} » : {len(urls)} résultats naturels")
        resultats += [(moteur, ligne["requete"], i, u) for i, u in enumerate(urls, 1)]
    return resultats


def fusionner_client(client: str, dossier: Path, sortie: Path, avec_brave: bool,
                     avec_apify: bool = True) -> int:
    requetes = _lire_csv(dossier / "requetes.csv")
    resultats: list[tuple[str, str, int, str]] = []
    cle_apify = os.environ.get("APIFY_TOKEN", "").strip() if avec_apify else ""
    if avec_apify and not cle_apify:
        print("Apify non interrogé : variable APIFY_TOKEN absente, lecture des pages enregistrées",
              file=sys.stderr)
    a_capturer = []
    for moteur in MOTEURS:
        trouves = _par_apify(requetes, dossier, cle_apify, moteur) if cle_apify else None
        if trouves is None:
            a_capturer.append(moteur)
        else:
            resultats += trouves
    for ligne in requetes:
        for moteur in a_capturer:
            nom = f"{moteur}_{ligne['numero']}"
            capture = _capture(dossier, moteur, ligne["numero"])
            if capture is None:
                print(f"Manque : {nom}.html (« {ligne['requete']} »)", file=sys.stderr)
                continue
            try:
                urls = lire(capture.read_bytes(), moteur, ligne["requete"])
            except CaptureErreur as erreur:
                print(f"Ignoré : {capture.name}, {erreur}", file=sys.stderr)
                continue
            print(f"{capture.name} : {len(urls)} résultats naturels")
            resultats += [(moteur, ligne["requete"], i, u) for i, u in enumerate(urls, 1)]

    cle = os.environ.get("BRAVE_API_KEY", "").strip()
    if avec_brave and not cle:
        print("Brave non interrogé : variable BRAVE_API_KEY absente", file=sys.stderr)
    elif avec_brave:
        try:
            trouves = chercher([l["requete"] for l in requetes], cle,
                               requetes[0]["langue"], requetes[0]["pays"])
        except BraveErreur as erreur:
            print(f"Brave non pris en compte : {erreur}", file=sys.stderr)
        else:
            print(f"brave : {sum(map(len, trouves.values()))} résultats")
            resultats += [("brave", q, i, u) for q, us in trouves.items() for i, u in enumerate(us, 1)]
    if not resultats:
        print("Aucun résultat : rien n'est écrit.", file=sys.stderr)
        return 1

    # Relancer la fusion ne perd pas les cercles déjà remplis à la main.
    saisis = {l["site"]: l["cercle"] for l in _lire_csv(sortie)} if sortie.exists() else {}
    plateformes = charger()
    lignes = fusionner(resultats)
    for fiche in lignes:
        fiche["famille"] = famille(fiche["site"], plateformes)
        if domaine(f"https://{fiche['site']}/") == domaine(f"https://{client}/"):
            fiche["cercle"] = "site client"
        else:
            fiche["cercle"] = "plateforme" if fiche["famille"] else saisis.get(fiche["site"], "")
    _ecrire_csv(sortie, COLONNES, lignes)

    par_source = {s: sum(l["source"] == s for l in lignes) for s in ("google", "bing", "brave")}
    print(f"Sites distincts : {len(lignes)} sur {len(resultats)} résultats ("
          + ", ".join(f"position donnée par {s} : {n}" for s, n in par_source.items()) + ")")
    a_remplir = sum(not l["cercle"] for l in lignes)
    print(f"Liste écrite : {sortie}" + (f" ; cercle à remplir pour {a_remplir} sites" if a_remplir else ""))
    return 0


def _charger_env(chemin: Path = Path(".env")) -> None:
    """Lignes CLE=valeur du .env (ignoré par Git) ; une variable déjà définie n'est pas écrasée."""
    if not chemin.exists():
        return
    for ligne in chemin.read_text(encoding="utf-8-sig").splitlines():
        cle, egal, valeur = ligne.strip().partition("=")
        if egal and cle and not cle.startswith("#"):
            os.environ.setdefault(cle.strip(), valeur.strip().strip("'\""))


def main(argv: list[str] | None = None) -> int:
    _charger_env()
    parser = argparse.ArgumentParser(prog="python -m src.recherche",
                                     description="Recherche des concurrents sur trois moteurs.")
    actions = parser.add_subparsers(dest="action", required=True)
    preparation = actions.add_parser("preparer", help="affiche les pages à enregistrer")
    preparation.add_argument("--requetes", nargs="+", required=True)
    preparation.add_argument("--langue", default="fr")
    preparation.add_argument("--pays", default="FR")
    fusion = actions.add_parser("fusionner", help="fusionne Google, Bing et Brave")
    fusion.add_argument("--sans-brave", action="store_true")
    fusion.add_argument("--captures", action="store_true",
                        help="lire les pages enregistrées à la main au lieu d'interroger Apify")
    for action in (preparation, fusion):
        action.add_argument("--client", required=True, help="domaine du client, ex. exemple.fr")
    args = parser.parse_args(argv)
    client = args.client.strip().lower()
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", client):
        parser.error("--client attend un domaine, ex. exemple.fr")
    dossier = Path("data/recherche") / client
    if args.action == "preparer":
        return preparer(dossier, args.requetes, args.langue, args.pays.upper())
    if not (dossier / "requetes.csv").exists():
        parser.error("lancer d'abord `python -m src.recherche preparer`")
    return fusionner_client(client, dossier, Path(f"data/resultats_{client}.csv"),
                            not args.sans_brave, not args.captures)


if __name__ == "__main__":
    sys.exit(main())
