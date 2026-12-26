"""CLI : python -m src.collecte --url <site>

Passage unique : découverte des URLs (le sitemap s'il existe, sinon les liens de la page de
départ), puis contenu de chaque page extrait à sa première visite. Écrit l'inventaire
(url, section, statut HTTP constaté, sitemap d'origine) et le CSV de contenu.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from .client import DELAI_DEFAUT, ClientPoli
from .decouverte import normaliser, sections
from .pages import AIDE_DELAI, _positif, delai_valide, ecrire_contenu, passage_unique, resumer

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
        "--max-pages", type=_positif(int), default=None, metavar="N",
        help="ne visite que les N premières URLs découvertes",
    )
    parser.add_argument(
        "--dossier", type=Path, default=Path("data"),
        help="dossier des CSV inventaire_<site>.csv et contenu_<site>.csv (défaut : %(default)s)",
    )
    args = parser.parse_args(argv)

    url = normaliser(args.url if "://" in args.url else f"https://{args.url}")
    if url is None:
        parser.error(f"URL invalide : {args.url}")

    client = ClientPoli(args.delai)
    decouverte, lignes, nb_repetes = passage_unique(url, client, args.max_pages)
    for message in decouverte.avertissements:
        print(f"Attention : {message}", file=sys.stderr)
    if not decouverte.urls:
        print("Aucune URL autorisée trouvée : aucun CSV écrit.", file=sys.stderr)
        return 1

    print(f"Source des URLs : {decouverte.source} ({decouverte.sitemaps_lus} sitemap(s) lu(s))")
    print(f"URLs trouvées : {len(decouverte.urls)} ; visitées : {len(lignes)}")
    print(f"URLs exclues par robots.txt : {decouverte.interdites}")

    nom = re.sub(r"[^a-z0-9.-]+", "_", urlsplit(url).netloc)
    inventaire = args.dossier / f"inventaire_{nom}.csv"
    inventaire.parent.mkdir(parents=True, exist_ok=True)
    statuts = {str(l["url"]): str(l["statut_http"]) for l in lignes}
    par_section = sections(decouverte.urls)
    with inventaire.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(["url", "section", "statut_http", "sitemap_origine"])
        for page in decouverte.urls:  # statut vide : URL au-delà de --max-pages, non visitée
            ecrivain.writerow(
                [page, par_section[page], statuts.get(page, ""), decouverte.origines[page]]
            )
    compte = Counter(statuts.get(u) or "non visitée" for u in decouverte.urls)
    print("Statuts HTTP : " + ", ".join(f"{s} = {n}" for s, n in compte.most_common()))

    contenu = args.dossier / f"contenu_{nom}.csv"
    ecrire_contenu(lignes, contenu)
    analysees = resumer(lignes, nb_repetes)
    print(f"Inventaire écrit : {inventaire}")
    print(f"Contenu écrit : {contenu}")
    return 0 if analysees else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrompu : aucun CSV écrit.", file=sys.stderr)
        sys.exit(130)
