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
    ("catégorie", re.compile(r"product_cat[-_.].*|sitemap_collections_\d+\.xml")),
    ("produit", re.compile(
        r"product-sitemap\d*\.xml|wp-sitemap-posts-product-\d+\.xml|sitemap_products_\d+\.xml")),
    ("éditorial", re.compile(
        r"post-sitemap\d*\.xml|wp-sitemap-posts-post-\d+\.xml|sitemap_blogs_\d+\.xml")),
)


def type_declare(sitemap_origine: str | None) -> str | None:
    """Type annoncé par le nom du sitemap, ou None (autre nom, lien d'accueil, vide)."""
    if not sitemap_origine:
        return None
    nom = unquote(urlsplit(sitemap_origine.strip()).path).rsplit("/", 1)[-1].lower()
    for type_page, motif in _MOTIFS:
        if motif.fullmatch(nom):
            return type_page
    return None
