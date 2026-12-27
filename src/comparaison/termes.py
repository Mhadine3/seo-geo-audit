"""Préparation des mots-clés : variantes regroupées, titres nettoyés, marques, exclusions.

L'extraction des mots-clés (trois niveaux) est dans `expressions.py` ; un mot-clé « est dans » une
page quand il fait partie des expressions extraites de son texte, de son titre ou de son H1. Il n'y a
pas de recherche de texte brut : « huile d'argan » et « huile argan » ont la même clé.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from collections import Counter
from pathlib import Path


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


SEUIL_DERNIER_SEGMENT = 5  # % des titres du site qu'un dernier segment doit terminer pour être retiré
PASSES = 2


def _retirer_moitie(decoupes: list[list[str]]) -> list[list[str]]:
    presence = Counter(s for segments in decoupes for s in {x.lower() for x in segments})
    n = len(decoupes)
    frequents = {s for s, c in presence.items() if 2 * c >= n}
    return [[s for s in segments if s.lower() not in frequents] for segments in decoupes]


def _contient_marque(segment: str, marques) -> bool:
    from .expressions import cle_expression

    mots, expressions = marques
    cles = cle_expression(segment).split()
    if any(c in mots for c in cles):
        return True
    return any(
        cles[i:i + len(e.split())] == e.split() for e in expressions for i in range(len(cles))
    )


def _retirer_dernier(decoupes: list[list[str]], marques) -> list[list[str]]:
    """Retire le dernier segment d'un titre à plusieurs segments s'il termine au moins 5 % des
    titres du site, ou s'il contient un mot de marque. Un titre d'un seul segment le garde."""
    n = len(decoupes)
    fins = Counter(segments[-1].lower() for segments in decoupes if segments)
    sortie = []
    for segments in decoupes:
        if len(segments) >= 2 and (
            100 * fins[segments[-1].lower()] >= SEUIL_DERNIER_SEGMENT * n
            or _contient_marque(segments[-1], marques)
        ):
            segments = segments[:-1]
        sortie.append(segments)
    return sortie


def nettoyer_titres(titres: list[str], marques=(frozenset(), frozenset())) -> list[str]:
    """Retire de chaque titre le nom de la boutique (amendement 006 §B.1), deux fois de suite :
    1. le segment présent dans au moins la moitié des titres du site ;
    2. le dernier segment s'il termine au moins 5 % des titres, ou s'il contient un mot de marque.
    Séparateurs : « | », « – », « · », « - » entouré d'espaces."""
    decoupes = [[s.strip() for s in _SEPARATEUR.split(titre) if s.strip()] for titre in titres]
    for _ in range(PASSES):
        decoupes = _retirer_dernier(_retirer_moitie(decoupes), marques)
    return [" | ".join(segments) for segments in decoupes]


def _lire(chemin: Path, colonnes: list[str]) -> list[dict[str, str]]:
    with Path(chemin).open(encoding="utf-8-sig", newline="") as fichier:
        lignes = list(csv.DictReader(fichier, delimiter=";"))
    if lignes and set(colonnes) - set(lignes[0]):
        raise ValueError(f"{chemin} : colonnes {colonnes} attendues")
    return lignes


def charger_marques(chemin: Path) -> tuple[frozenset[str], frozenset[str]]:
    """(mots de marque, expressions de marque), en clés : un mot de marque exclut tout mot-clé qui
    le contient ; une expression n'exclut que le mot-clé identique."""
    from .expressions import cle_expression

    lignes = _lire(chemin, COLONNES_MARQUES)
    mots = frozenset(cle_expression(l["terme"]) for l in lignes if l["type"] == "mot")
    expressions = frozenset(cle_expression(l["terme"]) for l in lignes if l["type"] == "expression")
    return mots, expressions


def est_marque(cle: str, marques: tuple[frozenset[str], frozenset[str]]) -> bool:
    mots, expressions = marques
    return cle in expressions or any(m in mots for m in cle.split())


def charger_exclusions(chemin: Path) -> frozenset[str]:
    """Expressions à écarter (amendement §B.3), en clés ; fichier `terme`, séparateur « ; »."""
    from .expressions import cle_expression

    return frozenset(cle_expression(l["terme"]) for l in _lire(chemin, ["terme"]) if l["terme"].strip())


def est_exclu(cle: str, exclusions: frozenset[str]) -> bool:
    """Un mot-clé est écarté s'il est une exclusion ou la contient mot pour mot."""
    mots = cle.split()
    for e in exclusions:
        n = e.split()
        if any(mots[i:i + len(n)] == n for i in range(len(mots) - len(n) + 1)):
            return True
    return False
