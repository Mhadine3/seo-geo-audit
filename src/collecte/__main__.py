"""CLI : python -m src.collecte --url <site>"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from .client import DELAI_DEFAUT, ClientPoli, CollecteErreur
from .decouverte import decouvrir, normaliser, sections


def _positif(type_nombre):
    def convertir(texte: str):
        valeur = type_nombre(texte)
        if not 0 <= valeur < float("inf"):
            raise argparse.ArgumentTypeError("doit être un nombre positif ou nul")
        return valeur

    return convertir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.collecte",
        description="Inventaire des URLs publiques d'un site (robots.txt respecté).",
    )
    parser.add_argument("--url", required=True, help="site à inventorier")
    parser.add_argument(
        "--delai", type=_positif(float), default=DELAI_DEFAUT,
        help="secondes entre deux requêtes (défaut : %(default)s ; "
        "un Crawl-delay plus long dans robots.txt l'emporte)",
    )
    parser.add_argument(
        "--max-statuts", type=_positif(int), default=None, metavar="N",
        help="ne vérifie le statut HTTP que des N premières URLs ; "
        "les autres restent dans le CSV avec un statut vide",
    )
    parser.add_argument(
        "--sortie", type=Path, help="CSV de sortie (défaut : data/inventaire_<site>.csv)"
    )
    args = parser.parse_args(argv)

    url = normaliser(args.url if "://" in args.url else f"https://{args.url}")
    if url is None:
        parser.error(f"URL invalide : {args.url}")

    client = ClientPoli(args.delai)
    resultat = decouvrir(url, client)
    for message in resultat.avertissements:
        print(f"Attention : {message}", file=sys.stderr)
    if not resultat.urls:
        print("Aucune URL autorisée trouvée : aucun CSV écrit.", file=sys.stderr)
        return 1

    par_section = sections(resultat.urls)
    print(f"Sitemaps lus : {resultat.sitemaps_lus}")
    print(f"URLs trouvées : {len(resultat.urls)}")
    print(f"URLs exclues par robots.txt : {resultat.interdites}")
    print("Pages par section :")
    for section, nombre in Counter(par_section.values()).most_common():
        print(f"  {nombre:>6}  {section}")

    total = len(resultat.urls)
    a_verifier = total if args.max_statuts is None else min(args.max_statuts, total)
    if a_verifier:
        minutes = a_verifier * client.delai / 60
        print(
            f"Vérification de {a_verifier} statut(s), une requête toutes les "
            f"{client.delai:g} s : au moins {minutes:.1f} min",
            flush=True,
        )

    nom = re.sub(r"[^a-z0-9.-]+", "_", urlsplit(url).netloc)
    sortie = args.sortie or Path("data") / f"inventaire_{nom}.csv"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    statuts: Counter[str] = Counter()
    with sortie.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(["url", "section", "statut_http"])
        for rang, page in enumerate(resultat.urls):
            statut = ""  # vide = non vérifié
            if rang < a_verifier:
                try:
                    statut = str(client.statut(page))
                except CollecteErreur:
                    statut = "erreur"
            statuts[statut or "non vérifié"] += 1
            ecrivain.writerow([page, par_section[page], statut])
            fichier.flush()  # une interruption ne perd pas les lignes déjà vérifiées

    print("Statuts HTTP : " + ", ".join(f"{s} = {n}" for s, n in statuts.most_common()))
    print(f"Inventaire écrit : {sortie}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrompu : le CSV éventuel est partiel.", file=sys.stderr)
        sys.exit(130)
