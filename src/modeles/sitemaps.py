"""Type de page déclaré par le sitemap d'origine.

Beaucoup de sites séparent eux-mêmes produits, catégories et articles dans des sitemaps nommés :
c'est une déclaration du site, plus fiable qu'un nom de dossier. Seul le nom du fichier compte,
sans ses paramètres (`sitemap_products_1.xml?from=1&to=2`). Les motifs sont ancrés sur le nom
entier : `product_tag-sitemap.xml`, `category-sitemap.xml`, `page-sitemap.xml` et `sitemap.xml`
ne déclarent rien.

Utilisé par `classifieur.classer` seulement quand la colonne `sitemap_origine` est présente ;
`etiqueter` (étiquettes d'entraînement) ne la voit jamais.
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

_MOTIFS = (
    ("catégorie", re.compile(
        r"product_cat[-_.].*|sitemap_collections_\d+\.xml|wp-sitemap-taxonomies-product_cat-\d+\.xml")),
    ("produit", re.compile(
        r"product-sitemap\d*\.xml|wp-sitemap-posts-product-\d+\.xml|sitemap_products_\d+\.xml")),
    ("éditorial", re.compile(
        r"post-sitemap\d*\.xml|wp-sitemap-posts-post-\d+\.xml|sitemap_blogs_\d+\.xml")),
)
# Sitemaps qui déclarent une famille sans dire un type de page (utilisés par `familles.py`).
_STRUCTURES = (
    ("éditorial", re.compile(r"category-sitemap\d*\.xml")),
    ("information", re.compile(
        r"page-sitemap\d*\.xml|wp-sitemap-posts-page-\d+\.xml|sitemap_pages_\d+\.xml")),
)


def _nom(sitemap_origine: str | None) -> str:
    if not sitemap_origine:
        return ""
    return unquote(urlsplit(sitemap_origine.strip()).path).rsplit("/", 1)[-1].lower()


def structure_declaree(sitemap_origine: str | None) -> str | None:
    """« éditorial » (`category-sitemap.xml`), « information » (sitemap de pages) ou None."""
    nom = _nom(sitemap_origine)
    for famille, motif in _STRUCTURES:
        if motif.fullmatch(nom):
            return famille
    return None


def type_declare(sitemap_origine: str | None) -> str | None:
    """Type annoncé par le nom du sitemap, ou None (autre nom, lien d'accueil, vide)."""
    nom = _nom(sitemap_origine)
    for type_page, motif in _MOTIFS:
        if motif.fullmatch(nom):
            return type_page
    return None
