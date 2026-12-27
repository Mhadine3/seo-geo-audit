"""Relier les niveaux (amendement 006 §D), sur les manques seulement.

1. Repli : un sujet ou une précision est replié dans un manque plus long qui le contient si celui-ci
   garde au moins 80 % des pages dédiées des concurrents. Un mot seul n'est jamais replié.
2. Parent d'une précision : le manque plus court, d'au moins 2 mots, qu'elle contient ; le plus long
   d'abord, puis celui qui a le plus de pages dédiées chez les concurrents, puis l'ordre alphabétique.
3. Thème d'une expression sans parent : parmi ses mots dédiés chez au moins 3 concurrents, celui qui
   a le moins de pages dédiées chez eux (« savon de Marseille » va sous « marseille », pas « savon »).
4. Mots seuls sans expression : liste « mots à vérifier ».
Comparaisons exactes (entiers et fractions), aucun arrondi.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction

from .statuts import MANQUES, SEUIL_CONCURRENTS

REPLI_PART = Fraction(4, 5)  # 80 % des pages dédiées des concurrents ; validé par Mouad, non ajusté


@dataclass(frozen=True)
class Entree:
    cle: str
    forme: str
    statut: str
    couvrants: int
    mediane: Fraction | None
    pages_concurrents: int  # pages dédiées de tous les concurrents mesurés, site entier

    @property
    def mots(self) -> tuple[str, ...]:
        return tuple(self.cle.split())

    @property
    def nb_mots(self) -> int:
        return len(self.mots)


def rang(e: Entree) -> tuple:
    """Classement du §4 : concurrents qui couvrent, médiane, ordre alphabétique."""
    return (-e.couvrants, -(e.mediane or 0), e.forme, e.cle)


@dataclass
class Arbre:
    repli: dict[str, Entree] = field(default_factory=dict)  # clé repliée -> manque qui la contient
    parent: dict[str, Entree] = field(default_factory=dict)
    theme: dict[str, Entree] = field(default_factory=dict)
    enfants: dict[str, list[Entree]] = field(default_factory=dict)  # expression -> précisions dessous
    sous_theme: dict[str, list[Entree]] = field(default_factory=dict)  # thème -> expressions sans parent
    themes: list[Entree] = field(default_factory=list)  # thèmes qui ont au moins une expression
    a_verifier: list[Entree] = field(default_factory=list)  # mots seuls manques sans expression
    sans_theme: list[Entree] = field(default_factory=list)  # expressions dont aucun mot n'est un thème
    manques: dict[int, int] = field(default_factory=dict)  # niveau (nb de mots) -> manques avant repli
    rangees: int = 0  # expressions dans l'arbre


def _sous_suites(mots: tuple[str, ...]):
    n = len(mots)
    for i in range(n):
        for j in range(i + 1, n + 1):
            if j - i < n:
                yield mots[i:j]


def construire(entrees: list[Entree]) -> Arbre:
    arbre = Arbre()
    manques = [e for e in entrees if e.statut in MANQUES]
    for e in manques:
        niv = min(e.nb_mots, 3)
        arbre.manques[niv] = arbre.manques.get(niv, 0) + 1
    contenants: dict[tuple[str, ...], list[Entree]] = defaultdict(list)
    for e in manques:
        for sous in _sous_suites(e.mots):
            contenants[sous].append(e)

    expressions = [e for e in manques if e.nb_mots >= 2]
    for e in expressions:
        candidats = [
            c for c in contenants[e.mots]
            if REPLI_PART * e.pages_concurrents <= c.pages_concurrents
        ]
        if candidats:
            arbre.repli[e.cle] = min(candidats, key=lambda c: (-c.pages_concurrents, -c.nb_mots, c.forme, c.cle))

    gardees = sorted((e for e in expressions if e.cle not in arbre.repli), key=lambda e: (e.nb_mots, e.cle))
    arbre.rangees = len(gardees)
    par_mots = {e.mots: e for e in gardees}
    themes_possibles = {e.cle: e for e in entrees if e.nb_mots == 1 and e.couvrants >= SEUIL_CONCURRENTS}

    for e in gardees:  # du plus court au plus long : le thème du parent est déjà connu
        parents = [par_mots[sous] for sous in _sous_suites(e.mots) if len(sous) >= 2 and sous in par_mots]
        if e.nb_mots >= 3 and parents:
            parent = min(parents, key=lambda p: (-p.nb_mots, -p.pages_concurrents, p.forme, p.cle))
            arbre.parent[e.cle] = parent
            arbre.enfants.setdefault(parent.cle, []).append(e)
            arbre.theme[e.cle] = arbre.theme[parent.cle]
            continue
        candidats = [themes_possibles[m] for m in dict.fromkeys(e.mots) if m in themes_possibles]
        if not candidats:
            arbre.sans_theme.append(e)
            continue
        theme = min(candidats, key=lambda t: (t.pages_concurrents, t.cle))
        arbre.theme[e.cle] = theme
        arbre.sous_theme.setdefault(theme.cle, []).append(e)

    for liste in list(arbre.enfants.values()) + list(arbre.sous_theme.values()):
        liste.sort(key=rang)
    arbre.sans_theme.sort(key=rang)
    arbre.themes = sorted((themes_possibles[c] for c in arbre.sous_theme), key=rang)
    sous_un_theme = set(arbre.sous_theme)
    arbre.a_verifier = sorted(
        (e for e in manques if e.nb_mots == 1 and e.cle not in sous_un_theme), key=rang
    )
    return arbre
