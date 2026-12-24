"""Corpus public de vraies pages web, converti au format CSV de l'étape 2.

WCXB (Web Content eXtraction Benchmark), Murrough Foley, 2026, licence CC-BY-4.0
https://github.com/Murrough-Foley/web-content-extraction-benchmark — arXiv:2605.21097

2 008 pages, 7 types annotés par les auteurs, lots `dev` et `test` séparés. La version est
figée par son commit : le même corpus est reconstruit sur n'importe quelle machine.
Les types annotés ne servent JAMAIS à étiqueter l'entraînement : uniquement à évaluer.
"""

from __future__ import annotations

import csv
import gzip
import json
import subprocess
from pathlib import Path

from ..collecte.contenu import analyser, compteurs
from ..collecte.decouverte import normaliser, sections
from .regles import est_accueil

DEPOT = "https://github.com/Murrough-Foley/web-content-extraction-benchmark"
COMMIT = "c039d5ee9f5a3a984a0e167e63aacd04e76e78a9"

# Correspondance fixée avant toute évaluation. « catégorie » = page qui liste des éléments à
# parcourir, produits ou contenus. WCXB n'a pas de type « accueil » : c'est l'URL racine.
CORRESPONDANCE = {
    "article": "éditorial",
    "product": "produit",
    "collection": "catégorie",
    "listing": "catégorie",
    "service": "service",
    "forum": "autre",
    "documentation": "autre",
}


def telecharger(dossier: Path) -> None:
    """Récupère le commit figé avec git (environ 200 Mo sur disque)."""
    if (dossier / ".git").exists():
        actuel = subprocess.run(
            ["git", "-C", str(dossier), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        if actuel == COMMIT:
            return
    dossier.mkdir(parents=True, exist_ok=True)
    for commande in (
        ["init", "-q"],
        ["fetch", "-q", "--depth", "1", DEPOT, COMMIT],
        ["-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"],
    ):
        subprocess.run(["git", "-C", str(dossier), *commande], check=True)


def convertir(dossier: Path, sortie: Path) -> tuple[int, int]:
    """Écrit une ligne par page : colonnes de l'étape 2, plus `lot`, `type_source`, `reference`.

    Renvoie (pages écrites, pages écartées car sans URL).
    """
    lignes = []
    sans_url = 0
    for lot in ("dev", "test"):
        for annotation in sorted((dossier / lot / "ground-truth").glob("*.json")):
            donnees = json.loads(annotation.read_text(encoding="utf-8"))
            url = normaliser(donnees.get("url") or "")
            if url is None:
                sans_url += 1  # ni règle d'URL ni contrôle de domaine possibles
                continue
            html = gzip.decompress((dossier / lot / "html" / f"{annotation.stem}.html.gz").read_bytes())
            type_source = donnees["_internal"]["page_type"]["primary"]
            lignes.append({
                "url": url,
                "section": sections([url])[url],
                "lot": lot,
                "type_source": type_source,
                "reference": "accueil" if est_accueil(url) else CORRESPONDANCE[type_source],
                **compteurs(analyser(html, "utf-8")),
            })
    sortie.parent.mkdir(parents=True, exist_ok=True)
    with sortie.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.DictWriter(fichier, list(lignes[0]))
        ecrivain.writeheader()
        ecrivain.writerows(lignes)
    return len(lignes), sans_url
