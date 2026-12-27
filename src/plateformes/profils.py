"""Chargement des profils de plateforme (`profils/*.toml`).

Un profil dit comment reconnaître la plateforme (signatures), comment elle déclare le type d'une page
(gabarits, adresses, noms de sitemap) et quels pièges elle a. Les motifs d'adresse et de sitemap
s'appliquent à tout site, plateforme reconnue ou non : c'est ce qui garde les résultats d'aujourd'hui.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DOSSIER = Path(__file__).with_name("profils")
FAMILLES = ("produit", "catégorie", "éditorial", "information")
FORT, FAIBLE = "fort", "faible"  # force d'un gabarit : ce que la page contient / « page écrite à la main »
INCONNUE = "inconnue"
TYPES_SITEMAP = ("type_categorie", "type_produit", "type_editorial", "structure_editorial", "structure_information")


@dataclass(frozen=True)
class Profil:
    nom: str
    boutique: bool
    pieges: tuple[str, ...]
    fichiers: tuple[str, ...]  # signatures : fragments d'adresses de fichiers propres (minuscules)
    generators: tuple[str, ...]  # signatures : fragments du contenu de la balise generator (minuscules)
    classes_body: tuple[tuple[str, str, str], ...]  # (classe de <body>, famille, force) ; dans chaque force, la première présente décide
    suffixes: tuple[tuple[re.Pattern, str, str], ...]  # (motif du dernier segment d'adresse, famille, force)
    dossiers_information: tuple[str, ...]
    dossiers_editorial: tuple[str, ...]
    sitemaps: dict[str, tuple[str, ...]]
    fiche_produit: str = ""
    categorie: str = ""
    seuil_fiches: int = 0
    dossier_numero_information: str = ""


def _lire(chemin: Path) -> Profil:
    brut = tomllib.loads(chemin.read_text(encoding="utf-8"))
    adresses, sitemaps = brut.get("adresses", {}), brut.get("sitemaps", {})
    signatures = brut.get("signatures", {})
    entrees = brut.get("gabarits", {}).get("body", [])
    for e in (*entrees, *adresses.get("suffixes", [])):
        if e.get("force") not in (FORT, FAIBLE):  # aucune valeur par défaut : chaque gabarit dit sa force
            raise ValueError(f"{chemin.name} : force « fort » ou « faible » absente de {e}")
    classes = tuple((g["classe"], g["famille"], g["force"]) for g in entrees)
    suffixes = tuple((re.compile(s["motif"]), s["famille"], s["force"]) for s in adresses.get("suffixes", []))
    for _, famille, _ in (*classes, *suffixes):
        if famille not in FAMILLES:
            raise ValueError(f"{chemin.name} : famille inconnue {famille!r}")
    inconnus = set(sitemaps) - set(TYPES_SITEMAP)
    if inconnus:
        raise ValueError(f"{chemin.name} : clés de sitemap inconnues {sorted(inconnus)}")
    return Profil(
        nom=brut["nom"], boutique=bool(brut["boutique"]), pieges=tuple(brut.get("pieges", ())),
        fichiers=tuple(f.lower() for f in signatures.get("fichiers", ())),
        generators=tuple(g.lower() for g in signatures.get("generator", ())),
        classes_body=classes, suffixes=suffixes,
        dossiers_information=tuple(adresses.get("dossiers_information", ())),
        dossiers_editorial=tuple(adresses.get("dossiers_editorial", ())),
        sitemaps={k: tuple(v) for k, v in sitemaps.items()},
        fiche_produit=adresses.get("fiche_produit", ""), categorie=adresses.get("categorie", ""),
        seuil_fiches=int(adresses.get("seuil_fiches", 0)),
        dossier_numero_information=adresses.get("dossier_numero_information", ""),
    )


@lru_cache(maxsize=1)
def profils() -> dict[str, Profil]:
    """nom -> profil, dans l'ordre alphabétique des fichiers."""
    liste = [_lire(f) for f in sorted(DOSSIER.glob("*.toml"))]
    return {p.nom: p for p in liste}


def motifs_sitemap(type_motif: str) -> re.Pattern:
    """Un motif unique (à appliquer en `fullmatch`) pour tous les profils."""
    morceaux = [m for p in profils().values() for m in p.sitemaps.get(type_motif, ())]
    return re.compile("|".join(f"(?:{m})" for m in morceaux) if morceaux else r"(?!)")


def _union(champ: str) -> tuple:
    return tuple(dict.fromkeys(v for p in profils().values() for v in getattr(p, champ)))


def dossiers_information() -> frozenset[str]:
    return frozenset(_union("dossiers_information"))


def dossiers_editorial() -> frozenset[str]:
    return frozenset(_union("dossiers_editorial"))


def suffixes_adresse() -> tuple[tuple[re.Pattern, str, str], ...]:
    """Les suffixes de tous les profils, le plus long d'abord comme dans le profil (ordre du fichier)."""
    return tuple(s for p in profils().values() for s in p.suffixes)
