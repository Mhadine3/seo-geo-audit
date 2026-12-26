"""Échantillonnage stratifié par section, le même pour le client et pour les concurrents.

Un site dont l'inventaire compte au plus SEUIL_ENTIER URLs est collecté en entier. Au-delà,
dans chaque section (voir `decouverte.sections`), les URLs sont prises dans l'ordre de
l'inventaire (ordre déclaré par les sitemaps). Une section de N URLs, N > n, donne les rangs
⌊i·N/n⌋ pour i = 0…n−1 : une URL sur k = N/n environ, réparties sur toute la section, jamais
les n premières. Une section de n URLs ou moins est gardée entière. Sans hasard : le même
inventaire donne toujours le même échantillon.

`ordre_de_visite` règle l'ordre dans lequel l'échantillon est parcouru : si la collecte d'un
site est coupée en route, les pages déjà vues sont réparties sur toutes les sections au lieu
d'être les premières du sitemap.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path

PAR_SECTION = 200  # URLs gardées au plus par section
SEUIL_ENTIER = 1000  # inventaire total jusqu'auquel le site est collecté en entier
COLONNES_EFFECTIFS = ["section", "urls_total", "urls_echantillon"]


def rangs(total: int, par_section: int = PAR_SECTION) -> list[int]:
    """Rangs gardés dans une section de `total` URLs."""
    if par_section < 1:
        raise ValueError("par_section doit valoir au moins 1")
    if total <= par_section:
        return list(range(total))
    return [i * total // par_section for i in range(par_section)]


def echantillonner(
    entrees: list[dict], par_section: int = PAR_SECTION, toujours: Iterable[str] = (),
    seuil_entier: int | None = None,
) -> tuple[list[dict], dict[str, tuple[int, int]]]:
    """Renvoie (entrées gardées, dans l'ordre de l'inventaire ; section -> (total, gardées)).

    `entrees` : dicts avec au moins `url` et `section`, l'inventaire complet du site. Au plus
    `seuil_entier` entrées (défaut : SEUIL_ENTIER) : tout est gardé. `toujours` : URLs gardées en plus du tirage (la
    page de départ, déjà téléchargée pendant la découverte), comptées dans leur section.
    """
    par_section_urls: dict[str, list[int]] = {}
    for position, entree in enumerate(entrees):
        par_section_urls.setdefault(str(entree["section"]), []).append(position)
    entier = len(entrees) <= (SEUIL_ENTIER if seuil_entier is None else seuil_entier)
    gardees: set[int] = set()
    for positions in par_section_urls.values():
        gardes = range(len(positions)) if entier else rangs(len(positions), par_section)
        gardees.update(positions[r] for r in gardes)
    forcees = set(toujours)
    gardees.update(p for p, e in enumerate(entrees) if e["url"] in forcees)
    effectifs = {
        section: (len(positions), sum(p in gardees for p in positions))
        for section, positions in par_section_urls.items()
    }
    return [e for p, e in enumerate(entrees) if p in gardees], effectifs


def _inverse_binaire(rang: int, bits: int = 32) -> float:
    """Suite de van der Corput : 0 ; 0,5 ; 0,25 ; 0,75 ; 0,125…"""
    valeur = 0
    for i in range(bits):
        if rang >> i & 1:
            valeur |= 1 << (bits - 1 - i)
    return valeur / (1 << bits)


def ordre_de_visite(entrees: list[dict]) -> list[int]:
    """Positions des `entrees` dans l'ordre de visite (une permutation complète).

    La clé d'une URL est l'inverse binaire de son rang dans sa section ; tri par clé, puis par
    position dans l'inventaire. À tout moment chaque section est avancée d'à peu près la même
    part, et les pages vues sont réparties sur toute la section. Sans hasard.
    """
    rang_dans_section: dict[str, int] = {}
    cles = []
    for position, entree in enumerate(entrees):
        section = str(entree["section"])
        rang = rang_dans_section.get(section, 0)
        rang_dans_section[section] = rang + 1
        cles.append((_inverse_binaire(rang), position))
    return [position for _, position in sorted(cles)]


def ecrire_effectifs(effectifs: dict[str, tuple[int, int]], chemin: Path) -> None:
    """Une ligne par section : effectif total et effectif échantillonné."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier)
        ecrivain.writerow(COLONNES_EFFECTIFS)
        ecrivain.writerows([s, total, garde] for s, (total, garde) in effectifs.items())
