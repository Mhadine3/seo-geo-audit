"""CLI : python -m src.extraction --contenu data/contenu_<site>.csv"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .mots_cles import LITTERAUX_CODE, charger_contenu, mots_cles_par_section, resumer
from .tfidf import DOSSIER_STOPWORDS, ConfigTfidf


def _au_moins_un(texte: str) -> int:
    valeur = int(texte)
    if valeur < 1:
        raise argparse.ArgumentTypeError("doit être au moins 1")
    return valeur


def main(argv: list[str] | None = None) -> int:
    langues = sorted(f.stem for f in DOSSIER_STOPWORDS.glob("*.txt"))
    parser = argparse.ArgumentParser(
        prog="python -m src.extraction",
        description="Mots-clés et bigrammes (TF-IDF) d'un site, par section d'URL.",
    )
    parser.add_argument("--contenu", type=Path, required=True, help="CSV de l'étape 2")
    parser.add_argument(
        "--langues", nargs="+", choices=langues, default=langues,
        help="stopwords à appliquer ; indiquer la langue du site (défaut : toutes)",
    )
    parser.add_argument(
        "--top", type=_au_moins_un, default=20,
        help="mots et bigrammes gardés par section dans le CSV (défaut : %(default)s)",
    )
    parser.add_argument(
        "--sortie", type=Path,
        help="CSV de sortie (défaut : data/mots_cles_<site>.csv) ; le résumé .md est à côté",
    )
    args = parser.parse_args(argv)

    try:
        pages, ecartees = charger_contenu(args.contenu)
    except (OSError, ValueError) as erreur:
        parser.error(f"contenu illisible : {erreur}")
    choisies = tuple(dict.fromkeys(args.langues))
    tableau = mots_cles_par_section(pages, ConfigTfidf(choisies, LITTERAUX_CODE), args.top)
    if tableau.empty:
        print("Aucun mot-clé : aucune page avec du texte.", file=sys.stderr)
        return 1

    site = args.contenu.stem.removeprefix("contenu_")
    sortie = args.sortie or Path("data") / f"mots_cles_{site}.csv"
    resume = sortie.with_name(sortie.stem + ".md")  # with_suffix couperait « .com »
    sortie.parent.mkdir(parents=True, exist_ok=True)
    tableau.to_csv(sortie, index=False, encoding="utf-8")
    resume.write_text(resumer(tableau, pages, ecartees, site, choisies), encoding="utf-8")
    print(f"Pages analysées : {len(pages)} ; écartées : {ecartees}")
    print(f"Tableau écrit : {sortie}")
    print(f"Résumé écrit : {resume}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
