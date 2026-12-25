"""CLI : python -m src.collecte.pages --inventaire data/inventaire_<site>.csv

Lit l'inventaire de l'étape 1, récupère chaque page et écrit une ligne par page.
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from collections import Counter
from pathlib import Path

from .__main__ import _positif
from .client import DELAI_DEFAUT, REDIRECTIONS_MAX, TYPES_HTML, ClientPoli, CollecteErreur
from .contenu import Page, analyser, blocs_gabarit, blocs_repetes, compteurs
from .decouverte import meme_site, normaliser

COLONNES = [
    "url", "section", "statut_http", "erreur", "url_finale", "titre", "meta_description",
    "h1_nombre", "h1", "h2_nombre", "h2", "mots", "mots_code", "prix", "montants_nombre", "avis",
    "cta_nombre", "cta", "livraison", "retours", "offre_principale", "offres_meme_niveau",
    "offres_nombre", "texte",
]
REFUS_MAX = 5  # refus ou pannes consécutifs avant de laisser le site tranquille

journal = logging.getLogger("collecte.pages")


def _deja_ecartee(statut: str) -> bool:
    """Erreur client déjà constatée à l'étape 1 : inutile de redemander."""
    return statut.isdecimal() and 400 <= int(statut) < 500 and statut != "429"


def recuperer(
    client: ClientPoli, url: str, connues: set[str]
) -> tuple[str, str, str, Page | None]:
    """Renvoie (statut HTTP, erreur, URL finale, page). Toute erreur devient un texte.

    Une redirection interne est suivie, sauf vers une URL de `connues` : elle a déjà sa
    ligne, la compter deux fois fausserait les totaux. Les cibles suivies y sont ajoutées.
    """
    statut, finale = "", url
    try:
        for _ in range(REDIRECTIONS_MAX + 1):
            reponse = client.page(finale)
            statut = str(reponse.statut)
            if not reponse.redirection:
                break
            cible = normaliser(reponse.redirection)
            if cible is None or not meme_site(cible, url):
                return statut, f"redirige hors du site : {reponse.redirection}", finale, None
            if cible in connues:
                return statut, f"redirige vers une page déjà listée : {cible}", finale, None
            connues.add(cible)
            finale = cible
        else:
            return statut, "trop de redirections", finale, None
        if reponse.statut != 200:
            return statut, f"HTTP {statut}", finale, None
        if reponse.type_contenu not in TYPES_HTML:
            return statut, f"pas du HTML ({reponse.type_contenu or 'type absent'})", finale, None
        return statut, "", finale, analyser(reponse.corps, reponse.encodage)
    except CollecteErreur as erreur:
        return statut, str(erreur).removeprefix(f"{finale} : "), finale, None
    except Exception as erreur:  # HTML pathologique : une page ne doit pas arrêter le site
        journal.debug("%s", finale, exc_info=True)
        return statut, f"analyse impossible ({type(erreur).__name__})", finale, None


def collecter(
    inventaire: list[dict[str, str]], client: ClientPoli
) -> tuple[list[dict[str, str | int]], int]:
    """Renvoie (lignes du CSV, nombre de blocs répétés retirés)."""
    lignes: list[dict[str, str | int]] = []
    pages: list[Page | None] = []
    refus = 0
    interrompu = ""
    connues = {entree["url"] for entree in inventaire}
    for rang, entree in enumerate(inventaire, 1):
        url, connu = entree["url"], entree["statut_http"]
        page, finale = None, ""
        if interrompu:
            statut, erreur = connu, interrompu
        elif _deja_ecartee(connu):
            statut, erreur = connu, f"HTTP {connu} (étape 1)"
        else:
            try:
                statut, erreur, finale, page = recuperer(client, url, connues)
            except KeyboardInterrupt:
                statut, erreur = connu, "non visitée (interruption)"
                interrompu = erreur
            suspect = page is None and statut in ("", "403", "429", "500", "502", "503", "504")
            refus = refus + 1 if suspect else 0
            if refus == REFUS_MAX:
                interrompu = "non visitée (arrêt après refus répétés)"
                journal.error("%d échecs de suite : arrêt de la collecte sur ce site", refus)
        if erreur and erreur != interrompu:
            journal.warning("[%d/%d] %s : %s", rang, len(inventaire), url, erreur)
        elif page:
            journal.info("[%d/%d] %s", rang, len(inventaire), url)
            if not page.blocs:
                journal.warning("%s : aucun texte visible dans le HTML reçu", url)
        lignes.append(
            {
                "url": url, "section": entree["section"], "statut_http": statut,
                "erreur": erreur, "url_finale": finale if page else "",
            }
        )
        pages.append(page)

    repetes = blocs_repetes((str(l["section"]), p) for l, p in zip(lignes, pages) if p)
    gabarit = blocs_gabarit(p for p in pages if p)
    for ligne, page in zip(lignes, pages):
        if page:
            ligne.update(compteurs(page, repetes, gabarit))
    return lignes, len(repetes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.collecte.pages",
        description="Contenu et compteurs des pages d'un inventaire (robots.txt respecté).",
    )
    parser.add_argument("--inventaire", type=Path, required=True, help="CSV de l'étape 1")
    parser.add_argument(
        "--delai", type=_positif(float), default=DELAI_DEFAUT,
        help="secondes entre deux requêtes (défaut : %(default)s ; "
        "un Crawl-delay plus long dans robots.txt l'emporte)",
    )
    parser.add_argument(
        "--max-pages", type=_positif(int), metavar="N", help="ne traite que les N premières pages"
    )
    parser.add_argument(
        "--sortie", type=Path, help="CSV de sortie (défaut : data/contenu_<site>.csv)"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        with args.inventaire.open(encoding="utf-8-sig", newline="") as fichier:
            lecteur = csv.DictReader(fichier)
            inventaire = list(lecteur)
    except OSError as erreur:
        parser.error(f"inventaire illisible : {erreur}")
    if not {"url", "section", "statut_http"} <= set(lecteur.fieldnames or ()):
        parser.error("inventaire invalide : colonnes url, section, statut_http attendues")
    if args.max_pages is not None and args.max_pages < len(inventaire):
        journal.info("Limité à %d pages sur %d", args.max_pages, len(inventaire))
        inventaire = inventaire[: args.max_pages]
    if not inventaire:
        parser.error("aucune page à traiter")

    lignes, nb_repetes = collecter(inventaire, ClientPoli(args.delai))

    site = args.inventaire.stem.removeprefix("inventaire_")
    sortie = args.sortie or Path("data") / f"contenu_{site}.csv"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    with sortie.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.DictWriter(fichier, COLONNES)
        ecrivain.writeheader()
        ecrivain.writerows(lignes)

    analysees = [ligne for ligne in lignes if "mots" in ligne]
    print(f"Pages analysées : {len(analysees)} / {len(lignes)}")
    for motif, nombre in Counter(
        str(l["erreur"]).split(" : ")[0] for l in lignes if l["erreur"]
    ).most_common():
        print(f"  {nombre:>6}  {motif}")
    print(f"Blocs répétés retirés du texte : {nb_repetes}")
    print(f"Contenu écrit : {sortie}")
    return 0 if analysees else 1


if __name__ == "__main__":
    sys.exit(main())
