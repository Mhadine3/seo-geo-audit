"""Plateformes de contenu, jamais collectées comme concurrents (liste : plateformes.csv)."""

from __future__ import annotations

import csv
from pathlib import Path

from ..modeles.classifieur import domaine

FICHIER = Path(__file__).with_name("plateformes.csv")


def charger() -> dict[str, str]:
    """domaine -> famille (vidéo, forum, encyclopédie...)."""
    with FICHIER.open(encoding="utf-8", newline="") as fichier:
        return {ligne["domaine"]: ligne["famille"] for ligne in csv.DictReader(fichier)}


def famille(site: str, plateformes: dict[str, str]) -> str:
    return plateformes.get(domaine(f"https://{site}/"), "")
