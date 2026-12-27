"""Statut d'un mot-clé (architecture 006 §4). Fractions exactes : la moitié exacte est « couvert »."""

from __future__ import annotations

from fractions import Fraction
from statistics import median

SEUIL_CONCURRENTS = 3  # « au moins 3 concurrents sur 6 couvrent » ; validé par Mouad, non ajusté
PART_MIN_DE_LA_MEDIANE = Fraction(1, 2)  # validé par Mouad, non ajusté
POINT_FORT_PAGES_CLIENT = 2
POINT_FORT_CONCURRENTS_MAX = 1

ABSENT, SANS_PAGE, FAIBLE, COUVERT, POINT_FORT, NON_RETENU = (
    "absent", "sans page", "faible", "couvert", "point fort", "non retenu",
)
MANQUES = (ABSENT, SANS_PAGE, FAIBLE)


def mediane(parts: list[Fraction]) -> Fraction | None:
    return Fraction(median(parts)) if parts else None


def statut(
    dediees_client: int, mentions_client: int, pages_client: int,
    concurrents: list[tuple[int, int]],
) -> tuple[str, int, Fraction | None]:
    """`concurrents` : (pages dédiées, pages analysées) de chaque concurrent mesuré.

    Renvoie (statut, nombre de concurrents qui couvrent, médiane de leur part de pages dédiées).
    Une part est un rapport à la taille du site : une petite et une grande boutique de même part
    pèsent pareil.
    """
    parts = [Fraction(d, n) for d, n in concurrents if d >= 1 and n]
    couvrants = len(parts)
    med = mediane(parts)
    if couvrants >= SEUIL_CONCURRENTS:
        if dediees_client == 0:
            return (ABSENT if mentions_client == 0 else SANS_PAGE), couvrants, med
        part_client = Fraction(dediees_client, pages_client)
        if part_client < PART_MIN_DE_LA_MEDIANE * med:
            return FAIBLE, couvrants, med
        return COUVERT, couvrants, med
    if dediees_client >= POINT_FORT_PAGES_CLIENT and couvrants <= POINT_FORT_CONCURRENTS_MAX:
        return POINT_FORT, couvrants, med
    return NON_RETENU, couvrants, med
