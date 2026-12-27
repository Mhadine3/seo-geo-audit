"""Extraction des mots-clés à trois niveaux (amendement 006 du 27/12/2026, §A).

Une seule extraction sert aux trois niveaux, aux pages dédiées comme aux mentions :
- thème : 1 mot plein ; sujet : 2 mots pleins ; précision : 3 ou 4 mots pleins ;
- mots de liaison acceptés à l'intérieur, jamais comptés : de, du, des, d', à, au, aux, en, la, le, les, l', pour ;
- tout autre mot vide (et, sans, avec, ou…) coupe l'expression ;
- « bio », « biologique(s) » sont ignorés sans couper ;
- la ponctuation, un tiret entouré d'espaces, un nombre ou une contenance (125g, 500 ml) coupent ;
- sont écartées : une expression qui répète un mot, ou qui finit par « lait ».
`src/extraction/tfidf.py` n'est pas utilisé ni modifié : seuls ses fichiers de mots vides sont lus.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from .termes import a_une_lettre, cle_mot

LIAISON = frozenset({"de", "du", "des", "d", "à", "au", "aux", "en", "la", "le", "les", "l", "pour"})
IGNORES = frozenset({"bio", "bios", "biologique", "biologiques"})
UNITES = frozenset({"g", "kg", "mg", "ml", "cl", "dl", "l", "cm", "mm", "m"})
LIAISONS_MAX = 2  # mots de liaison de suite entre deux mots pleins ; au-delà, l'expression est coupée
MOTS_MAX = 4
TERMINE_PAR = "lait"
_DOSSIER_MOTS_VIDES = Path(__file__).resolve().parents[1] / "extraction" / "stopwords"
_COUPURE = re.compile(r"""[^\w\s'’-]|(?<=\s)-|-(?=\s)|^-|-$|_""")


@lru_cache(maxsize=1)
def mots_vides() -> frozenset[str]:
    mots: set[str] = set()
    for langue in ("fr", "en"):
        for ligne in (_DOSSIER_MOTS_VIDES / f"{langue}.txt").read_text(encoding="utf-8").splitlines():
            mots.update(unicodedata.normalize("NFC", ligne.split("#", 1)[0]).lower().split())
    return frozenset(mots - LIAISON)


def niveau(nb_mots: int) -> str:
    return "thème" if nb_mots == 1 else "sujet" if nb_mots == 2 else "précision"


@lru_cache(maxsize=200_000)
def _cle(mot: str) -> str:
    return cle_mot(mot)


def segments(texte: str) -> list[list[tuple[str, str]]]:
    """Le texte en suites de jetons sans coupure : [(genre, jeton)], genre « mot » ou « liaison »."""
    texte = unicodedata.normalize("NFC", texte or "").lower()
    suites: list[list[tuple[str, str]]] = []
    courante: list[tuple[str, str]] = []

    def couper() -> None:
        nonlocal courante
        if courante:
            suites.append(courante)
        courante = []

    vides = mots_vides()
    for bloc in re.split(r"\n+", texte):
        # coupures par ponctuation : on remplace par un jeton de coupure
        bloc = _COUPURE.sub(" \x00 ", bloc)
        apres_nombre = False
        for jeton in re.split(r"[\s'’-]+", bloc):
            if not jeton:
                continue
            if jeton == "\x00":
                couper()
                apres_nombre = False
            elif any(c.isdigit() for c in jeton):
                couper()
                apres_nombre = True
            elif apres_nombre and jeton in UNITES:
                continue  # contenance : « 500 ml »
            else:
                apres_nombre = False
                if jeton in IGNORES:
                    continue
                if jeton in LIAISON:
                    courante.append(("liaison", jeton))
                elif jeton in vides or len(jeton) < 2 or not a_une_lettre(jeton):
                    couper()
                else:
                    courante.append(("mot", jeton))
        couper()
    return suites


def _afficher(jetons: list[str]) -> str:
    sortie = ""
    for jeton in jetons:
        sortie += jeton + ("'" if jeton in ("d", "l") else "") if not sortie else (
            ("" if sortie.endswith("'") else " ") + jeton + ("'" if jeton in ("d", "l") else ""))
    return sortie


def _valide(cles: tuple[str, ...]) -> bool:
    if len(cles) == 1:
        return True
    return len(set(cles)) == len(cles) and cles[-1] != TERMINE_PAR


class Extracteur:
    """Expressions d'une chaîne : clé (mots pleins regroupés) -> formes de surface rencontrées."""

    def termes(self, texte: str, univers: set[str] | frozenset[str] | None = None) -> dict[str, set[str]]:
        """Si `univers` est donné, seules les clés de l'univers sont gardées (et affichées)."""
        trouves: dict[str, set[str]] = {}
        for suite in segments(texte):
            mots: list[int] = []  # positions des mots pleins dans la suite
            for i, (genre, _) in enumerate(suite):
                if genre == "mot":
                    mots.append(i)
            # une série de mots pleins ne reste liée que si ≤ LIAISONS_MAX mots de liaison les séparent
            groupes: list[list[int]] = []
            for position in mots:
                if groupes and position - groupes[-1][-1] - 1 <= LIAISONS_MAX:
                    groupes[-1].append(position)
                else:
                    groupes.append([position])
            for groupe in groupes:
                for debut in range(len(groupe)):
                    for fin in range(debut, min(debut + MOTS_MAX, len(groupe))):
                        positions = groupe[debut:fin + 1]
                        cles = tuple(_cle(suite[p][1]) for p in positions)
                        if not _valide(cles):
                            continue
                        cle = " ".join(cles)
                        if univers is not None and cle not in univers:
                            continue
                        morceau = suite[positions[0]:positions[-1] + 1]
                        trouves.setdefault(cle, set()).add(_afficher([j for _, j in morceau]))
        return trouves


def cle_expression(texte: str) -> str:
    """Clé d'un mot-clé écrit à la main (marques, exclusions), avec les mêmes règles que l'extraction.
    Une marque est écrite en entier : on garde tous ses mots pleins, mots de liaison retirés."""
    return " ".join(_cle(j) for suite in segments(texte) for genre, j in suite if genre == "mot")
