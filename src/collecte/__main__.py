"""CLI : python -m src.collecte --url <site>

Passage unique : découverte des URLs (le sitemap s'il existe, sinon les liens de la page de
départ), filtre de langue, échantillon stratifié par section, puis contenu de chaque page gardée extrait à sa
première visite. Écrit l'inventaire (toutes les URLs : url, section, statut HTTP constaté,
sitemap d'origine), les effectifs par section, les URLs exclues par langue et le CSV de contenu.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from .client import DELAI_DEFAUT, ClientPoli
from .decouverte import normaliser
from .echantillon import PAR_SECTION, ecrire_effectifs
from .archive import Archive
from .langues import LANGUE_DEFAUT
from .pages import (
    AIDE_DELAI, AIDE_LANGUE, AIDE_PAR_SECTION, _au_moins_un, _positif, compter_exclues,
    delai_valide, ecrire_contenu, ecrire_inventaire, ecrire_langues, passage_unique, resumer,
)

__all__ = ["_positif", "main"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.collecte",
        description="Inventaire et contenu des pages publiques d'un site, en un seul passage "
        "(robots.txt respecté).",
    )
    parser.add_argument("--url", required=True, help="site à collecter")
    parser.add_argument("--delai", type=delai_valide, default=DELAI_DEFAUT, help=AIDE_DELAI)
    parser.add_argument(
        "--par-section", type=_au_moins_un, default=PAR_SECTION, metavar="N", help=AIDE_PAR_SECTION
    )
    parser.add_argument("--langue", default=LANGUE_DEFAUT, help=AIDE_LANGUE)
    parser.add_argument(
        "--dossier", type=Path, default=Path("data"),
        help="dossier des CSV inventaire_<site>.csv et contenu_<site>.csv (défaut : %(default)s)",
    )
    args = parser.parse_args(argv)

    url = normaliser(args.url if "://" in args.url else f"https://{args.url}")
    if url is None:
        parser.error(f"URL invalide : {args.url}")

    client = ClientPoli(args.delai)
    nom = re.sub(r"[^a-z0-9.-]+", "_", urlsplit(url).netloc)
    archive = Archive(args.dossier / f"html_{nom}", args.dossier / f"html_{nom}.csv")
    decouverte, lignes, nb_repetes, effectifs = passage_unique(
        url, client, args.par_section, langue=args.langue, archive=archive
    )
    for message in decouverte.avertissements:
        print(f"Attention : {message}", file=sys.stderr)
    if not decouverte.urls:
        print("Aucune URL autorisée trouvée : aucun CSV écrit.", file=sys.stderr)
        return 1

    if not decouverte.retenues:
        print(f"Aucune page dans la langue {args.langue} : aucun CSV écrit.", file=sys.stderr)
        return 1
    exclues = compter_exclues(decouverte.exclues_langue)

    print(f"Source des URLs : {decouverte.source} ({decouverte.sitemaps_lus} sitemap(s) lu(s))")
    print(f"URLs trouvées : {len(decouverte.urls)} ; visitées : {len(lignes)}")
    print(f"URLs exclues par robots.txt : {decouverte.interdites}")
    print(f"URLs exclues par langue ({args.langue}) : {sum(exclues.values())}"
          + "".join(f" ; {p} {n}" for p, n in exclues.items()))

    inventaire = args.dossier / f"inventaire_{nom}.csv"
    statuts = ecrire_inventaire(decouverte, lignes, inventaire)
    effectifs_csv = args.dossier / f"sections_{nom}.csv"
    ecrire_effectifs(effectifs, effectifs_csv)
    ecrire_langues(exclues, args.dossier / f"langues_{nom}.csv")
    for section, (total, garde) in effectifs.items():
        print(f"  section {section} : {garde} / {total}")
    compte = Counter(statuts.get(u) or "hors échantillon" for u in decouverte.urls)
    print("Statuts HTTP : " + ", ".join(f"{s} = {n}" for s, n in compte.most_common()))

    contenu = args.dossier / f"contenu_{nom}.csv"
    ecrire_contenu(lignes, contenu)
    analysees = resumer(lignes, nb_repetes)
    print(f"Inventaire écrit : {inventaire}")
    print(f"Effectifs par section : {effectifs_csv}")
    print(f"HTML conservé : {archive.dossier} (index {archive.index})")
    print(f"Contenu écrit : {contenu}")
    return 0 if analysees else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrompu : aucun CSV écrit.", file=sys.stderr)
        sys.exit(130)
