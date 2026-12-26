"""Contenu des pages : une visite par page, une ligne par page.

`passage_unique` (utilisé par `python -m src.collecte --url <site>` et par
`python -m src.concurrents`) découvre les URLs, en tire l'échantillon stratifié par section
(`echantillon.py`), puis extrait le contenu de chaque page gardée à sa première visite ; la
page de départ, déjà lue pendant la découverte, n'est pas redemandée.

Une page de vérification anti-robot (`anti_robot.py`), même en HTTP 200, n'est pas analysée
et arrête la collecte du site : aucun contournement.

CLI : python -m src.collecte.pages --inventaire data/inventaire_<site>.csv
      reprend le contenu d'un inventaire existant (par exemple filtré sur une langue), avec le
      même échantillonnage.
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from collections import Counter
from pathlib import Path

from . import client as _client
from .anti_robot import LIBELLE as ANTI_ROBOT
from .anti_robot import verification_anti_robot
from .archive import Archive, maintenant
from .client import DELAI_DEFAUT, REDIRECTIONS_MAX, TYPES_HTML, ClientPoli, CollecteErreur
from .contenu import Page, analyser, blocs_gabarit, blocs_repetes, compteurs
from .decouverte import Decouverte, decouvrir, meme_site, normaliser, sections
from .echantillon import PAR_SECTION, echantillonner, ecrire_effectifs, ordre_de_visite
from .langues import LANGUE_DEFAUT, filtrer_langue, prefixe_etranger

COLONNES = [
    "url", "section", "statut_http", "erreur", "url_finale", "titre", "meta_description",
    "h1_nombre", "h1", "h2_nombre", "h2", "mots", "mots_code", "prix", "montants_nombre", "avis",
    "cta_nombre", "cta", "livraison", "retours", "offre_principale", "offres_meme_niveau",
    "offres_nombre", "texte", "collecte_le",
]
def _positif(type_nombre):
    def convertir(texte: str):
        valeur = type_nombre(texte)
        if not 0 <= valeur < float("inf"):
            raise argparse.ArgumentTypeError("doit être un nombre positif ou nul")
        return valeur

    return convertir


def _au_moins_un(texte: str) -> int:
    valeur = int(texte)
    if valeur < 1:
        raise argparse.ArgumentTypeError("doit valoir au moins 1")
    return valeur


def delai_valide(texte: str) -> float:
    """Délai de politesse en secondes : jamais sous DELAI_MIN."""
    valeur = _positif(float)(texte)
    if valeur < _client.DELAI_MIN:
        raise argparse.ArgumentTypeError(f"au moins {_client.DELAI_MIN:g} s entre deux requêtes")
    return valeur


AIDE_DELAI = ("secondes entre deux requêtes vers un même domaine (défaut et minimum : "
              "%(default)s ; un Crawl-delay plus long dans robots.txt s'applique)")
AIDE_LANGUE = ("langue gardée d'après le premier dossier de l'URL : les autres langues et les "
               "versions par pays sont exclues ; « toutes » désactive le filtre (défaut : %(default)s)")
AIDE_PAR_SECTION = ("URLs gardées au plus par section, réparties sur toute la section ; "
                    "petites sections entières (défaut : %(default)s)")
REFUS_MAX = 5  # refus ou pannes consécutifs avant de laisser le site tranquille
ARRET_ANTI_ROBOT = f"non visitée (arrêt : {ANTI_ROBOT})"
ARRET_429 = "non visitée (arrêt : 429 persistant)"

journal = logging.getLogger("collecte.pages")


def _deja_ecartee(statut: str) -> bool:
    """Erreur client déjà constatée à l'étape 1 : inutile de redemander."""
    return statut.isdecimal() and 400 <= int(statut) < 500 and statut != "429"


def recuperer(
    client: ClientPoli, url: str, connues: set[str], archive: Archive | None = None
) -> tuple[str, str, str, Page | None, str]:
    """Renvoie (statut HTTP, erreur, URL finale, page, instant). Toute erreur devient un texte.

    Une redirection interne est suivie, sauf vers une URL de `connues` : elle a déjà sa
    ligne, la compter deux fois fausserait les totaux. Les cibles suivies y sont ajoutées.
    Le HTML d'une page reçue en 200 (ni erreur, ni vérification anti-robot) est conservé par
    `archive` avant l'analyse. `instant` : moment de la première requête (UTC, ISO 8601).
    """
    statut, finale, instant = "", url, maintenant()
    try:
        for _ in range(REDIRECTIONS_MAX + 1):
            reponse = client.page(finale)
            statut = str(reponse.statut)
            if not reponse.redirection:
                break
            cible = normaliser(reponse.redirection)
            if cible is None or not meme_site(cible, url):
                return statut, f"redirige hors du site : {reponse.redirection}", finale, None, instant
            if cible in connues:
                return statut, f"redirige vers une page déjà listée : {cible}", finale, None, instant
            connues.add(cible)
            finale = cible
        else:
            return statut, "trop de redirections", finale, None, instant
        if reponse.statut != 200:
            return statut, f"HTTP {statut}", finale, None, instant
        if reponse.type_contenu not in TYPES_HTML:
            return statut, f"pas du HTML ({reponse.type_contenu or 'type absent'})", finale, None, instant
        protection = verification_anti_robot(reponse.corps)
        if protection:
            return statut, f"{ANTI_ROBOT} ({protection}, HTTP {statut})", finale, None, instant
        if archive:
            archive.garder(url, reponse.corps, reponse.encodage, instant, finale)
        return statut, "", finale, analyser(reponse.corps, reponse.encodage), instant
    except CollecteErreur as erreur:
        return statut, str(erreur).removeprefix(f"{finale} : "), finale, None, instant
    except Exception as erreur:  # HTML pathologique : une page ne doit pas arrêter le site
        journal.debug("%s", finale, exc_info=True)
        return statut, f"analyse impossible ({type(erreur).__name__})", finale, None, instant


def collecter(
    inventaire: list[dict[str, str]], client: ClientPoli,
    deja_lues: dict[str, tuple[str, bytes, str]] | None = None,
    archive: Archive | None = None,
) -> tuple[list[dict[str, str | int]], int]:
    """Renvoie (lignes du CSV, nombre de blocs répétés retirés).

    `deja_lues` : URL -> (URL finale, corps HTML, instant de réception) des pages déjà
    téléchargées, analysées sans nouvelle requête. `archive` : conserve le HTML des pages reçues.
    """
    deja_lues = deja_lues or {}
    # Visite répartie sur les sections, lignes remises dans l'ordre de l'inventaire à la fin.
    lignes: list[dict[str, str | int]] = [{} for _ in inventaire]
    pages: list[Page | None] = [None] * len(inventaire)
    instants = [""] * len(inventaire)
    refus = 0
    interrompu = ""
    connues = {entree["url"] for entree in inventaire}
    if archive:
        archive.commencer()  # l'index se remplit page après page
    for rang, position in enumerate(ordre_de_visite(inventaire), 1):
        entree = inventaire[position]
        url, connu = entree["url"], entree["statut_http"]
        page, finale, instant = None, "", ""
        if interrompu:
            statut, erreur = connu, interrompu
        elif url in deja_lues:
            finale, corps, instant = deja_lues[url]
            protection = verification_anti_robot(corps)
            if protection:
                statut, erreur = "200", f"{ANTI_ROBOT} ({protection}, HTTP 200)"
            else:
                if archive:
                    archive.garder(url, corps, None, instant, finale)
                statut, erreur, page = "200", "", analyser(corps)
        elif _deja_ecartee(connu):
            statut, erreur = connu, f"HTTP {connu} (étape 1)"
        else:
            try:
                statut, erreur, finale, page, instant = recuperer(client, url, connues, archive)
            except KeyboardInterrupt:
                statut, erreur = connu, "non visitée (interruption)"
                interrompu = erreur
            if statut == "429" and page is None:
                # Le client a déjà attendu et relancé (recul sur 429) : inutile d'insister.
                interrompu = ARRET_429
                journal.error("%s : 429 persistant, arrêt de la collecte sur ce site", url)
            suspect = page is None and statut in ("", "403", "500", "502", "503", "504")
            refus = refus + 1 if suspect else 0
            if refus == REFUS_MAX:
                interrompu = "non visitée (arrêt après refus répétés)"
                journal.error("%d échecs de suite : arrêt de la collecte sur ce site", refus)
        if erreur.startswith(ANTI_ROBOT):
            interrompu = ARRET_ANTI_ROBOT
            journal.error("%s : %s, arrêt de la collecte sur ce site", url, erreur)
        if erreur and erreur != interrompu:
            journal.warning("[%d/%d] %s : %s", rang, len(inventaire), url, erreur)
        elif page:
            journal.info("[%d/%d] %s", rang, len(inventaire), url)
            if not page.blocs:
                journal.warning("%s : aucun texte visible dans le HTML reçu", url)
        lignes[position] = {
            "url": url, "section": entree["section"], "statut_http": statut,
            "erreur": erreur, "url_finale": finale if page else "",
        }
        pages[position] = page
        instants[position] = instant
        if archive:
            archive.ajouter({**lignes[position], "collecte_le": instant})

    nb_repetes = calculer_compteurs(lignes, pages)
    for ligne, instant in zip(lignes, instants):
        ligne["collecte_le"] = instant
    return lignes, nb_repetes


def calculer_compteurs(lignes: list[dict], pages: list[Page | None]) -> int:
    """Ajoute les compteurs de chaque page analysée à sa ligne ; renvoie le nombre de blocs
    répétés retirés. Partagé par la collecte et le rejeu : même calcul, mêmes valeurs."""
    repetes = blocs_repetes((str(l["section"]), p) for l, p in zip(lignes, pages) if p)
    gabarit = blocs_gabarit(p for p in pages if p)
    for ligne, page in zip(lignes, pages):
        if page:
            ligne.update(compteurs(page, repetes, gabarit))
    return len(repetes)


def passage_unique(
    url: str, client: ClientPoli, par_section: int = PAR_SECTION,
    max_sitemaps: int | None = None, langue: str = LANGUE_DEFAUT, archive: Archive | None = None,
) -> tuple[Decouverte, list[dict[str, str | int]], int, dict[str, tuple[int, int]]]:
    """Découverte, filtre de langue, échantillon stratifié, puis contenu, une visite par page.

    Le filtre de langue passe avant le seuil des 1 000 URL : un site qui en compte 1 402 dont
    480 à garder est collecté en entier.

    Renvoie (découverte, lignes du CSV de contenu, nombre de blocs répétés retirés, effectifs
    par section : total et échantillonné). Les lignes portent le statut HTTP constaté :
    l'inventaire s'en déduit, sans requête de vérification à part.
    """
    decouverte = decouvrir(url, client, max_sitemaps)
    decouverte.exclues_langue = {
        u: p for u in decouverte.urls if (p := prefixe_etranger(u, langue))
    }
    retenues = decouverte.retenues
    if decouverte.urls and not retenues:
        decouverte.avertissements.append(f"aucune page dans la langue {langue}")
    par_url = sections(decouverte.urls)  # les mêmes sections que l'inventaire écrit
    inventaire = [{"url": u, "section": par_url[u], "statut_http": ""} for u in retenues]
    deja_lues = {}
    if decouverte.depart_html is not None and decouverte.depart in par_url and decouverte.depart in set(retenues):
        deja_lues[decouverte.depart] = (decouverte.depart, decouverte.depart_html, decouverte.depart_le)
    inventaire, effectifs = echantillonner(inventaire, par_section, deja_lues)
    lignes, nb_repetes = collecter(inventaire, client, deja_lues, archive) if inventaire else ([], 0)
    if archive and lignes:
        archive.ecrire_index(lignes)
    return decouverte, lignes, nb_repetes, effectifs


def compter_exclues(exclues: dict[str, str]) -> dict[str, int]:
    """URL -> préfixe devient préfixe -> nombre d'URLs exclues."""
    return dict(sorted(Counter(exclues.values()).items()))


def ecrire_langues(exclues: dict[str, int], chemin: Path) -> None:
    """`langues_<site>.csv` : une ligne par préfixe exclu (fichier présent même sans exclusion)."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(["prefixe", "urls_exclues"])
        ecrivain.writerows(exclues.items())


def ecrire_inventaire(
    decouverte: Decouverte, lignes: list[dict[str, str | int]], chemin: Path
) -> dict[str, str]:
    """Toutes les URLs découvertes (statut vide : hors échantillon, non visitée) ; renvoie les
    statuts constatés, URL -> statut HTTP."""
    statuts = {str(l["url"]): str(l["statut_http"]) for l in lignes}
    par_url = sections(decouverte.urls)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(["url", "section", "statut_http", "sitemap_origine"])
        ecrivain.writerows(
            [u, par_url[u], statuts.get(u, ""), decouverte.origines[u]] for u in decouverte.urls
        )
    return statuts


def ecrire_contenu(lignes: list[dict[str, str | int]], sortie: Path) -> None:
    sortie.parent.mkdir(parents=True, exist_ok=True)
    with sortie.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.DictWriter(fichier, COLONNES)
        ecrivain.writeheader()
        ecrivain.writerows(lignes)


def resumer(lignes: list[dict[str, str | int]], nb_repetes: int) -> int:
    """Affiche le bilan ; renvoie le nombre de pages analysées."""
    analysees = [ligne for ligne in lignes if "mots" in ligne]
    print(f"Pages analysées : {len(analysees)} / {len(lignes)}")
    for motif, nombre in Counter(
        str(l["erreur"]).split(" : ")[0] for l in lignes if l["erreur"]
    ).most_common():
        print(f"  {nombre:>6}  {motif}")
    print(f"Blocs répétés retirés du texte : {nb_repetes}")
    return len(analysees)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.collecte.pages",
        description="Contenu et compteurs des pages d'un inventaire (robots.txt respecté).",
    )
    parser.add_argument("--inventaire", type=Path, required=True, help="CSV de l'étape 1")
    parser.add_argument(
        "--delai", type=delai_valide, default=DELAI_DEFAUT, help=AIDE_DELAI,
    )
    parser.add_argument(
        "--par-section", type=_au_moins_un, default=PAR_SECTION, metavar="N", help=AIDE_PAR_SECTION
    )
    parser.add_argument("--langue", default=LANGUE_DEFAUT, help=AIDE_LANGUE)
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
    if not inventaire:
        parser.error("aucune page à traiter")
    urls_gardees, exclues = filtrer_langue((e["url"] for e in inventaire), args.langue)
    if not urls_gardees:
        parser.error(f"aucune page dans la langue {args.langue}")
    gardees = set(urls_gardees)
    inventaire = [e for e in inventaire if e["url"] in gardees]
    inventaire, effectifs = echantillonner(inventaire, args.par_section)
    journal.info("Échantillon : %d pages sur %d", len(inventaire), sum(t for t, _ in effectifs.values()))

    site = args.inventaire.stem.removeprefix("inventaire_")
    archive = Archive(args.inventaire.parent / f"html_{site}", args.inventaire.parent / f"html_{site}.csv")
    lignes, nb_repetes = collecter(inventaire, ClientPoli(args.delai), archive=archive)
    archive.ecrire_index(lignes)

    sortie = args.sortie or Path("data") / f"contenu_{site}.csv"
    ecrire_contenu(lignes, sortie)
    effectifs_csv = sortie.with_name(f"sections_{sortie.stem.removeprefix('contenu_')}.csv")
    ecrire_effectifs(effectifs, effectifs_csv)
    ecrire_langues(exclues, sortie.with_name(f"langues_{sortie.stem.removeprefix('contenu_')}.csv"))
    analysees = resumer(lignes, nb_repetes)
    print(f"Contenu écrit : {sortie}")
    print(f"Effectifs par section : {effectifs_csv}")
    return 0 if analysees else 1


if __name__ == "__main__":
    sys.exit(main())
