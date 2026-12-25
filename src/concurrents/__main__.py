"""CLI : python -m src.concurrents --resultats data/resultats_<client>.csv

Le fichier de résultats vient de `python -m src.recherche` : une ligne par site, classée selon
Google, puis Bing, puis Brave. La colonne `cercle` y est remplie à la main.

Cercles : « niche » (même offre que le client) puis « généraliste » (grande entreprise de
référence). Seuls ces deux cercles sont collectés. Les plateformes de contenu (vidéo, forums,
encyclopédies, réseaux sociaux : voir plateformes.csv) sont écartées quel que soit le cercle
saisi. Elles restent dans bilan.csv, comme les sites hors cercle et le client lui-même.

Chaque site reçoit un dossier avec les mêmes CSV que le client, produits par les mêmes étapes.
Un site qui bloque est noté dans bilan.csv et la collecte passe au suivant.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path
from statistics import median

from ..collecte.client import DELAI_DEFAUT, ECHEC_LOCAL, ClientPoli
from ..collecte.decouverte import sections
from ..collecte.pages import AIDE_DELAI, _positif, delai_valide, ecrire_contenu, passage_unique
from ..extraction import __main__ as etape_3
from ..modeles import __main__ as etape_4
from .plateformes import charger, famille

CERCLES = ("niche", "généraliste")
COLONNES = [
    "cercle", "site", "position", "source", "statut",
    "pages_listees", "pages_retenues", "pages_analysees", "mots_median", "remarque",
]
# Le texte d'une longue page dépasse la limite par défaut du module csv (131 072 caractères).
csv.field_size_limit(2**31 - 1)  # maximum accepté sous Windows
_REFUS_SITE = re.compile(r"HTTP (?:401|403|429|451)\b")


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
    url: str, nom: str, dossier: Path, options: argparse.Namespace
) -> dict[str, str | int]:
    """Étapes 1 à 4 sur un site. Renvoie les effectifs et une remarque pour le bilan.

    Découverte et contenu en un seul passage : chaque page n'est visitée qu'une fois.
    """
    decouverte, lignes, _ = passage_unique(
        url, ClientPoli(options.delai), options.max_pages, options.max_sitemaps
    )
    if not decouverte.urls:
        remarque = " ; ".join(decouverte.avertissements)
        return {"statut": statut_echec(remarque), "remarque": remarque}
    dossier.mkdir(parents=True, exist_ok=True)
    par_section = sections(decouverte.urls)
    statuts = {str(l["url"]): str(l["statut_http"]) for l in lignes}
    inventaire, contenu = dossier / f"inventaire_{nom}.csv", dossier / f"contenu_{nom}.csv"
    with inventaire.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(["url", "section", "statut_http"])
        ecrivain.writerows([u, par_section[u], statuts.get(u, "")] for u in decouverte.urls)
    ecrire_contenu(lignes, contenu)
    lignes = _lire(contenu)
    analysees = sum(ligne["mots"] != "" for ligne in lignes)
    remarques = list(decouverte.avertissements)
    motifs = Counter(l["erreur"].split(" : ")[0] for l in lignes if l["erreur"])
    remarques += [f"{motif} : {n} page(s)" for motif, n in motifs.most_common()]
    bilan = {"pages_listees": len(decouverte.urls), "pages_retenues": len(lignes),
             "pages_analysees": analysees}
    if not analysees:
        remarque = " ; ".join(remarques)
        return {**bilan, "statut": statut_echec(remarque), "remarque": remarque}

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
    parser.add_argument("--max-pages", type=_positif(int), default=20,
                        help="pages retenues par site (défaut : %(default)s)")
    parser.add_argument("--max-sitemaps", type=_positif(int), default=5,
                        help="sitemaps lus par site (défaut : %(default)s)")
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

    statuts: Counter[str] = Counter()
    with (racine / "bilan.csv").open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.DictWriter(fichier, COLONNES)
        ecrivain.writeheader()
        for rang, fiche in enumerate(sites, 1):
            site = str(fiche["site"])
            nom = site.replace(":", "_")
            garde = site in ancien
            if garde:
                bilan = {c: v for c, v in ancien[site].items() if c in COLONNES}
            elif fiche["ecart"]:
                bilan = {"statut": fiche["ecart"], "remarque": fiche["famille"]}
            else:
                print(f"\n=== [{rang}/{len(sites)}] {site} ({fiche['cercle']})", flush=True)
                try:
                    bilan = analyser_site(f"{options.schema}://{site}/", nom, racine / nom, options)
                except (Exception, SystemExit) as erreur:  # n'arrête pas les autres sites
                    bilan = {"statut": "non collecté",
                             "remarque": f"{type(erreur).__name__} : {erreur}"}
            ligne = {
                "cercle": fiche["cercle"], "site": site,
                "position": fiche["position"], "source": fiche["source"],
                "pages_listees": 0, "pages_retenues": 0, "pages_analysees": 0, **bilan,
                "mots_median": mots_median(racine / nom / f"contenu_{nom}.csv"),
            }
            ecrivain.writerow(ligne)
            fichier.flush()
            statuts[ligne["statut"]] += 1
            if not fiche["ecart"] and not garde:
                print(f"--> {ligne['statut']}, {ligne['pages_analysees']} page(s) analysée(s)",
                      flush=True)
    print("\nSites : " + ", ".join(f"{s} = {n}" for s, n in statuts.most_common()))
    print(f"Bilan écrit : {racine / 'bilan.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
