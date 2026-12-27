"""Préparation des mots-clés : termes de l'`Analyseur`, variantes regroupées, titres nettoyés, marques.

Un mot-clé « est dans » une page quand il fait partie des termes que l'`Analyseur` extrait de
son texte, de son titre ou de son H1 (mots et bigrammes, stopwords français et anglais). Il n'y a
pas de recherche de texte brut : « huile d'argan » et « huile argan » donnent le même bigramme.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from collections import Counter
from pathlib import Path

from ..extraction.tfidf import Analyseur, ConfigTfidf

PLURIEL_MIN = 5  # lettres au moins pour retirer un « s » ou un « x » final
_LETTRE = re.compile(r"[^\W\d_]")
_SEPARATEUR = re.compile(r"\s*[|–·]\s*|\s+-\s+")
COLONNES_MARQUES = ["site", "marque", "type", "terme"]


def sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte) if not unicodedata.combining(c))


def cle_mot(mot: str) -> str:
    """Minuscules, sans accents, pluriel simple en « s » ou « x » retiré (mots de 5 lettres au moins)."""
    mot = sans_accents(mot.lower())
    if len(mot) >= PLURIEL_MIN and mot[-1] in "sx":
        mot = mot[:-1]
    return mot


def cle_terme(terme: str) -> str:
    return " ".join(cle_mot(m) for m in terme.split())


def a_une_lettre(terme: str) -> bool:
    return bool(_LETTRE.search(terme))


def nettoyer_titres(titres: list[str]) -> list[str]:
    """Retire de chaque titre le segment présent dans au moins la moitié des titres du site
    (nom de la boutique). Séparateurs : « | », « – », « · », « - » entouré d'espaces."""
    decoupes = [[s.strip() for s in _SEPARATEUR.split(titre) if s.strip()] for titre in titres]
    presence = Counter(s for segments in decoupes for s in {x.lower() for x in segments})
    n = len(titres)
    frequents = {s for s, c in presence.items() if 2 * c >= n}
    return [" | ".join(s for s in segments if s.lower() not in frequents) for segments in decoupes]


def charger_marques(chemin: Path) -> tuple[frozenset[str], frozenset[str]]:
    """(mots de marque, expressions de marque), en clés : un mot de marque exclut tout mot-clé qui
    le contient ; une expression n'exclut que le mot-clé identique."""
    with Path(chemin).open(encoding="utf-8-sig", newline="") as fichier:
        lignes = list(csv.DictReader(fichier, delimiter=";"))
    if lignes and set(COLONNES_MARQUES) - set(lignes[0]):
        raise ValueError(f"{chemin} : colonnes {COLONNES_MARQUES} attendues")
    mots = frozenset(cle_terme(l["terme"]) for l in lignes if l["type"] == "mot")
    expressions = frozenset(cle_terme(l["terme"]) for l in lignes if l["type"] == "expression")
    return mots, expressions


def est_marque(cle: str, marques: tuple[frozenset[str], frozenset[str]]) -> bool:
    mots, expressions = marques
    return cle in expressions or any(m in mots for m in cle.split())


class Extracteur:
    """Termes d'une chaîne, avec leur clé de regroupement ; les termes sans lettre sont écartés."""

    def __init__(self) -> None:
        self._analyseur = Analyseur(ConfigTfidf())

    def termes(self, texte: str) -> dict[str, set[str]]:
        """clé -> formes de surface rencontrées (minuscules, accents gardés)."""
        trouves: dict[str, set[str]] = {}
        for terme in self._analyseur(texte or ""):
            if a_une_lettre(terme):
                trouves.setdefault(cle_terme(terme), set()).add(terme)
        return trouves
