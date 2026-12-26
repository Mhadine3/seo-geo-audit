"""Rejeu : refait `contenu_<site>.csv` depuis le HTML conservé, sans aucune requête.

CLI : python -m src.collecte.rejouer --dossier <dossier du site> [--site <nom>] [--sortie <csv>]

Lit `inventaire_<site>.csv` (sections), l'index `html_<site>.csv` (une ligne par URL de
l'échantillon, avec statut, erreur et fichier) et les pages conservées : `html/` dans le dossier
d'un concurrent, `html_<site>/` pour la commande simple. Le contenu refait est identique à
celui de la collecte (mêmes lignes, mêmes compteurs, même `collecte_le`) ; avec un code
d'extraction plus récent, il porte les nouveaux signaux sans recollecte.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from .archive import COLONNES_INDEX, lire_page
from .contenu import Page, analyser
from .pages import calculer_compteurs, ecrire_contenu, resumer


ANALYSE_IMPOSSIBLE = "analyse impossible"


def _lire(chemin: Path) -> list[dict[str, str]]:
    with chemin.open(encoding="utf-8-sig", newline="") as fichier:
        return list(csv.DictReader(fichier))


def rejouer(dossier: Path, site: str) -> tuple[list[dict[str, str | int]], int]:
    """Renvoie (lignes du contenu, blocs répétés retirés). Aucun accès réseau."""
    index = dossier / f"html_{site}.csv"
    pages_dir = dossier / "html" if (dossier / "html").is_dir() else dossier / f"html_{site}"
    sections = {l["url"]: l["section"] for l in _lire(dossier / f"inventaire_{site}.csv")}
    entrees = _lire(index)
    if entrees and not set(COLONNES_INDEX) <= set(entrees[0]):
        raise ValueError(f"index illisible : colonnes {COLONNES_INDEX} attendues")
    lignes: list[dict[str, str | int]] = []
    pages: list[Page | None] = []
    for entree in entrees:
        page = None
        erreur = entree["erreur"]
        # Une page reçue mais jamais analysée (« analyse impossible ») est réanalysée : c'est
        # le cas où l'archive sert le plus. Si l'analyse échoue encore, la ligne reste telle quelle.
        if entree["fichier"] and (not erreur or erreur.startswith(ANALYSE_IMPOSSIBLE)):
            try:
                page = analyser(lire_page(pages_dir, entree["fichier"]), entree["encodage"] or None)
                erreur = ""
            except Exception:  # même garde que la collecte : une page ne doit pas tout arrêter
                if not erreur:
                    raise
        lignes.append({
            "url": entree["url"], "section": sections[entree["url"]],
            "statut_http": entree["statut_http"], "erreur": erreur,
            "url_finale": entree["url_finale"] if page else "",
        })
        pages.append(page)
    nb_repetes = calculer_compteurs(lignes, pages)
    for ligne, entree in zip(lignes, entrees):
        ligne["collecte_le"] = entree["collecte_le"]
    return lignes, nb_repetes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.collecte.rejouer",
        description="Refait le contenu d'un site depuis le HTML conservé, sans requête.",
    )
    parser.add_argument("--dossier", type=Path, required=True,
                        help="dossier des CSV et du HTML du site")
    parser.add_argument("--site", help="nom du site, s'il y a plusieurs inventaires dans le dossier")
    parser.add_argument("--sortie", type=Path, help="CSV de sortie (défaut : contenu_<site>.csv)")
    args = parser.parse_args(argv)

    noms = sorted(f.stem.removeprefix("inventaire_") for f in args.dossier.glob("inventaire_*.csv"))
    site = args.site or (noms[0] if len(noms) == 1 else "")
    if not site:
        parser.error("site à préciser avec --site : " + (", ".join(noms) or "aucun inventaire trouvé"))
    try:
        lignes, nb_repetes = rejouer(args.dossier, site)
    except (OSError, KeyError, ValueError) as erreur:
        parser.error(f"rejeu impossible : {erreur}")
    sortie = args.sortie or args.dossier / f"contenu_{site}.csv"
    ecrire_contenu(lignes, sortie)
    analysees = resumer(lignes, nb_repetes)
    print(f"Contenu refait depuis le HTML conservé, sans requête : {sortie}")
    return 0 if analysees else 1


if __name__ == "__main__":
    sys.exit(main())
