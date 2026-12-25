"""Routeur de langue du chemin modèle : quel modèle texte lit la page.

Les règles de classification sont structurelles et communes à toutes les langues ; seul le
modèle texte est propre à une langue. La langue est détectée par py3langid : classifieur
bayésien naïf embarqué, hors ligne, sans hasard (même texte, même langue).

Replis, fixés d'avance :
- texte de moins de MOTS_MIN mots : la détection n'est pas fiable, la page prend la langue
  majoritaire de son site (domaine), comptée sur les pages au texte assez long ; un site sans
  aucune page assez longue prend LANGUE_DEFAUT ;
- langue sans modèle : le modèle LANGUE_DEFAUT (anglais).
"""

from __future__ import annotations

import re
from collections import Counter

import pandas as pd
import py3langid

LANGUE_DEFAUT = "en"
MOTS_MIN = 30  # fixé avant toute mesure, jamais ajusté sur un lot de test

REPLI_TEXTE_COURT = "texte court : langue du site"
REPLI_SITE_SANS_TEXTE = "texte court, site sans texte long : langue par défaut"
REPLI_SANS_MODELE = "langue sans modèle : modèle par défaut"

_MOT = re.compile(r"\w+")


def detecter(texte: str) -> str | None:
    """Code ISO 639-1 de la langue du texte, ou None s'il a moins de MOTS_MIN mots."""
    if len(_MOT.findall(texte)) < MOTS_MIN:
        return None
    return py3langid.classify(texte)[0]


def _majoritaire(langues: list[str]) -> str | None:
    """Langue la plus fréquente ; à égalité, l'ordre alphabétique décide (résultat stable)."""
    comptes = Counter(langues)
    return min(comptes, key=lambda l: (-comptes[l], l)) if comptes else None


def router(
    textes: pd.Series, sites: pd.Series, modeles_disponibles: set[str]
) -> pd.DataFrame:
    """Colonnes `langue` (retenue), `modele` (langue du modèle utilisé) et `repli` (motif, ou "")."""
    detectees = textes.map(detecter)
    par_site = {
        site: _majoritaire([l for l in groupe if pd.notna(l)])  # pandas range None en NaN
        for site, groupe in detectees.groupby(sites)
    }
    lignes = []
    for detectee, site in zip(detectees, sites):
        if pd.notna(detectee):
            langue, repli = detectee, ""
        elif par_site.get(site) is not None:
            langue, repli = par_site[site], REPLI_TEXTE_COURT
        else:
            langue, repli = LANGUE_DEFAUT, REPLI_SITE_SANS_TEXTE
        modele = langue
        if langue not in modeles_disponibles:
            modele, repli = LANGUE_DEFAUT, repli or REPLI_SANS_MODELE
        lignes.append((langue, modele, repli))
    return pd.DataFrame(lignes, index=textes.index, columns=["langue", "modele", "repli"])
