"""CLI : python -m src.concurrents --resultats data/resultats_<client>.csv

Le fichier de résultats vient de `python -m src.recherche` : une ligne par site, classée selon
Google, puis Bing, puis Brave. La colonne `cercle` y est remplie à la main.

Cercles : « niche » (même offre que le client) puis « généraliste » (grande entreprise de
référence). Seuls ces deux cercles sont collectés. Les plateformes de contenu (vidéo, forums,
encyclopédies, réseaux sociaux : voir plateformes.csv) sont écartées quel que soit le cercle
saisi. Elles restent dans bilan.csv, comme les sites hors cercle et le client lui-même.

Chaque site reçoit un dossier avec les mêmes CSV que le client, produits par les mêmes étapes
et le même échantillonnage stratifié par section. Les sites sont collectés en parallèle (un fil
par site, `--paralleles` au plus à la fois) ; une cadence commune garde au moins le délai, ou le
Crawl-delay s'il est plus long, entre deux requêtes vers un même domaine. Un site qui bloque
(HTTP 401/403/429/451, ou page de vérification anti-robot même en HTTP 200) est noté dans
bilan.csv et la collecte continue avec les autres.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

from ..collecte.anti_robot import LIBELLE as ANTI_ROBOT
from ..collecte.client import DELAI_DEFAUT, ECHEC_LOCAL, Cadence, ClientPoli
from ..collecte.echantillon import PAR_SECTION, ecrire_effectifs
from ..collecte.archive import Archive
from ..collecte.langues import LANGUE_DEFAUT
from ..collecte.pages import (
    AIDE_DELAI, AIDE_LANGUE, AIDE_PAR_SECTION, _au_moins_un, _positif, compter_exclues,
    delai_valide, ecrire_contenu, ecrire_inventaire, ecrire_langues, passage_unique,
)
from ..extraction import __main__ as etape_3
from ..modeles import __main__ as etape_4
from .plateformes import charger, famille

CERCLES = ("niche", "généraliste")
COLONNES = [
    "cercle", "site", "position", "source", "statut",
    "pages_listees", "pages_exclues_langue", "pages_retenues", "pages_analysees", "mots_median",
    "remarque",
]
# Le texte d'une longue page dépasse la limite par défaut du module csv (131 072 caractères).
csv.field_size_limit(2**31 - 1)  # maximum accepté sous Windows
_REFUS_SITE = re.compile(rf"HTTP (?:401|403|429|451)\b|{ANTI_ROBOT}")


def statut_echec(remarque: str) -> str:
    """Statut d'un site sans page analysée, d'après les erreurs relevées.

    « bloqué par le site » exige une réponse du site lui-même ; « échec local » veut dire que
    la connexion n'est jamais arrivée jusqu'à lui.
    """
    if _REFUS_SITE.search(remarque):
        return "bloqué par le site"
    if ECHEC_LOCAL in remarque:
        return "échec local"
    if "interdit par robots.txt" in remarque:
        return "interdit par robots.txt"
    if "site injoignable" in remarque:
        return "site injoignable"  # DNS, délai, TLS : origine non déterminable d'ici
    return "non collecté"


def lire_resultats(chemin: Path) -> list[dict]:
    """Sites à collecter d'abord (niche, puis généraliste, dans l'ordre de la liste fusionnée),
    écartés ensuite. `ecart` vaut "" pour un site à collecter, sinon le statut du bilan.
    """
    with chemin.open(encoding="utf-8-sig", newline="") as fichier:
        lignes = list(csv.DictReader(fichier))
    plateformes = charger()
    fiches: dict[str, dict] = {}
    for ligne in lignes:
        site, cercle = ligne["site"].strip().lower(), ligne["cercle"].strip()
        if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?", site):
            raise ValueError(f"site invalide : {site!r} (attendu : exemple.fr)")
        if site in fiches:
            raise ValueError(f"{site} apparaît deux fois")
        nom_famille = famille(site, plateformes)
        ecart = ""
        if nom_famille:
            ecart = "écarté : plateforme"
        elif cercle not in CERCLES:
            ecart = f"écarté : {cercle or 'cercle non renseigné'}"
        fiches[site] = {
            "site": site, "cercle": cercle, "position": int(ligne["position"]),
            "source": ligne["source"], "ecart": ecart, "famille": nom_famille,
        }
    return sorted(
        fiches.values(),
        key=lambda f: (f["ecart"], CERCLES.index(f["cercle"]) if not f["ecart"] else 0, f["position"]),
    )


def _lire(chemin: Path) -> list[dict[str, str]]:
    with chemin.open(encoding="utf-8", newline="") as fichier:
        return list(csv.DictReader(fichier))


def mots_median(contenu: Path) -> str:
    """Médiane des mots par page analysée. Très basse : texte sans doute chargé en JavaScript."""
    if not contenu.exists():
        return ""
    mots = [int(ligne["mots"]) for ligne in _lire(contenu) if ligne["mots"] != ""]
    return f"{median(mots):g}" if mots else ""


def analyser_site(
    url: str, nom: str, dossier: Path, options: argparse.Namespace, cadence: Cadence
) -> dict[str, str | int]:
    """Étapes 1 à 4 sur un site. Renvoie les effectifs et une remarque pour le bilan.

    Découverte et contenu en un seul passage : chaque page n'est visitée qu'une fois.
    """
    decouverte, lignes, _, effectifs = passage_unique(
        url, ClientPoli(options.delai, cadence), options.par_section, options.max_sitemaps,
        options.langue, Archive(dossier / "html", dossier / f"html_{nom}.csv"),
    )
    if not decouverte.urls:
        remarque = " ; ".join(decouverte.avertissements)
        return {"statut": statut_echec(remarque), "remarque": remarque}
    exclues = compter_exclues(decouverte.exclues_langue)
    if not decouverte.retenues:
        remarque = " ; ".join(decouverte.avertissements)
        return {"pages_listees": len(decouverte.urls), "pages_exclues_langue": sum(exclues.values()),
                "statut": "non collecté", "remarque": remarque}
    dossier.mkdir(parents=True, exist_ok=True)
    contenu = dossier / f"contenu_{nom}.csv"
    ecrire_inventaire(decouverte, lignes, dossier / f"inventaire_{nom}.csv")
    ecrire_effectifs(effectifs, dossier / f"sections_{nom}.csv")
    ecrire_langues(exclues, dossier / f"langues_{nom}.csv")
    ecrire_contenu(lignes, contenu)
    lignes = _lire(contenu)
    analysees = sum(ligne["mots"] != "" for ligne in lignes)
    remarques = list(decouverte.avertissements)
    motifs = Counter(l["erreur"].split(" : ")[0] for l in lignes if l["erreur"])
    remarques += [f"{motif} : {n} page(s)" for motif, n in motifs.most_common()]
    bilan = {"pages_listees": len(decouverte.urls), "pages_exclues_langue": sum(exclues.values()),
             "pages_retenues": len(lignes), "pages_analysees": analysees}
    bloque = any(l["erreur"].startswith(ANTI_ROBOT) for l in lignes)
    if bloque or not analysees:
        # Données partielles d'un site qui bloque : ni mots-clés ni types de page.
        remarque = " ; ".join(remarques)
        statut = "bloqué par le site" if bloque else statut_echec(remarque)
        return {**bilan, "statut": statut, "remarque": remarque}

    mots_cles = dossier / f"mots_cles_{nom}.csv"
    if etape_3.main(["--contenu", str(contenu), "--sortie", str(mots_cles),
                     "--langues", *options.langues]):
        remarques.append("étape 3 : aucun mot-clé")
    if etape_4.main(["predire", "--contenu", str(contenu)]):
        remarques.append("étape 4 : type de page non ajouté")
    return {**bilan, "statut": "collecté", "remarque": " ; ".join(remarques)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.concurrents", description="Étapes 1 à 4 sur chaque concurrent."
    )
    parser.add_argument("--resultats", type=Path, required=True)
    parser.add_argument("--dossier", type=Path, help="défaut : data/concurrents/<client>")
    parser.add_argument("--delai", type=delai_valide, default=DELAI_DEFAUT, help=AIDE_DELAI)
    parser.add_argument("--par-section", type=_au_moins_un, default=PAR_SECTION, metavar="N",
                        help=AIDE_PAR_SECTION)
    parser.add_argument("--langue", default=LANGUE_DEFAUT, help=AIDE_LANGUE)
    parser.add_argument("--max-sitemaps", type=_positif(int), default=None,
                        help="sitemaps lus au plus par site (défaut : tous ; une limite fausse "
                             "les effectifs par section)")
    parser.add_argument("--paralleles", type=_au_moins_un, default=8,
                        help="sites collectés en même temps (défaut : %(default)s)")
    parser.add_argument("--langues", nargs="+", default=["en", "fr"])
    parser.add_argument("--schema", choices=["https", "http"], default="https")
    parser.add_argument("--sites", nargs="+", metavar="SITE",
                        help="ne recollecte que ces sites ; les autres lignes du bilan sont gardées")
    options = parser.parse_args(argv)
    if not etape_4.MODELE.exists():
        parser.error("modèle absent : lancer d'abord `python -m src.modeles entrainer`")
    try:
        sites = lire_resultats(options.resultats)
    except (OSError, KeyError, ValueError) as erreur:
        parser.error(f"résultats illisibles : {erreur}")
    client = options.resultats.stem.removeprefix("resultats_")
    racine = options.dossier or Path("data/concurrents") / client
    racine.mkdir(parents=True, exist_ok=True)

    ancien: dict[str, dict[str, str]] = {}
    if options.sites:
        inconnus = set(options.sites) - {f["site"] for f in sites if not f["ecart"]}
        if inconnus:
            parser.error(f"pas à collecter d'après {options.resultats} : {', '.join(sorted(inconnus))}")
        if not (racine / "bilan.csv").exists():
            parser.error("--sites complète un bilan existant : lancer d'abord sans cette option")
        ancien = {l["site"]: l for l in _lire(racine / "bilan.csv") if l["site"] not in options.sites}

    cadence = Cadence()  # commune à tous les sites : délai par domaine tenu entre les fils

    def lancer(fiche: dict) -> dict:
        site = str(fiche["site"])
        print(f"=== début : {site} ({fiche['cercle']})", flush=True)
        try:
            return analyser_site(f"{options.schema}://{site}/", site.replace(":", "_"),
                                 racine / site.replace(":", "_"), options, cadence)
        except (Exception, SystemExit) as erreur:  # n'arrête pas les autres sites
            return {"statut": "non collecté", "remarque": f"{type(erreur).__name__} : {erreur}"}

    a_collecter = [f for f in sites if not f["ecart"] and f["site"] not in ancien]
    statuts: Counter[str] = Counter()
    with (ThreadPoolExecutor(max_workers=options.paralleles) as executeur,
          (racine / "bilan.csv").open("w", newline="", encoding="utf-8") as fichier):
        en_cours = {f["site"]: executeur.submit(lancer, f) for f in a_collecter}
        ecrivain = csv.DictWriter(fichier, COLONNES)
        ecrivain.writeheader()
        for fiche in sites:  # bilan dans l'ordre de la liste, chaque site dès qu'il est fini
            site = str(fiche["site"])
            nom = site.replace(":", "_")
            garde = site in ancien
            if garde:
                bilan = {c: v for c, v in ancien[site].items() if c in COLONNES}
            elif fiche["ecart"]:
                bilan = {"statut": fiche["ecart"], "remarque": fiche["famille"]}
            else:
                bilan = en_cours[site].result()
            ligne = {
                "cercle": fiche["cercle"], "site": site,
                "position": fiche["position"], "source": fiche["source"],
                "pages_listees": 0, "pages_exclues_langue": 0, "pages_retenues": 0,
                "pages_analysees": 0, **bilan,
                "mots_median": mots_median(racine / nom / f"contenu_{nom}.csv"),
            }
            ecrivain.writerow(ligne)
            fichier.flush()
            statuts[ligne["statut"]] += 1
            if not fiche["ecart"] and not garde:
                print(f"--> {site} : {ligne['statut']}, {ligne['pages_analysees']} page(s) "
                      "analysée(s)", flush=True)
    print("\nSites : " + ", ".join(f"{s} = {n}" for s, n in statuts.most_common()))
    print(f"Bilan écrit : {racine / 'bilan.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
