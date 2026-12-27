"""Type de page déclaré par le sitemap d'origine.

Beaucoup de sites séparent eux-mêmes produits, catégories et articles dans des sitemaps nommés :
c'est une déclaration du site, plus fiable qu'un nom de dossier. Seul le nom du fichier compte,
sans ses paramètres (`sitemap_products_1.xml?from=1&to=2`). Les motifs sont ancrés sur le nom
entier : `product_tag-sitemap.xml`, `category-sitemap.xml`, `page-sitemap.xml` et `sitemap.xml`
ne déclarent rien.

Les motifs sont dans les profils de plateforme (`src/plateformes/profils/*.toml`) et valent pour tout site,
plateforme reconnue ou non.

Utilisé par `classifieur.classer` seulement quand la colonne `sitemap_origine` est présente ;
`etiqueter` (étiquettes d'entraînement) ne la voit jamais.
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

from ..plateformes.profils import motifs_sitemap


def _nom(sitemap_origine: str | None) -> str:
    if not sitemap_origine:
        return ""
    return unquote(urlsplit(sitemap_origine.strip()).path).rsplit("/", 1)[-1].lower()


def structure_declaree(sitemap_origine: str | None) -> str | None:
    """« éditorial » (`category-sitemap.xml`), « information » (sitemap de pages) ou None."""
    nom = _nom(sitemap_origine)
    for famille, type_motif in (("éditorial", "structure_editorial"), ("information", "structure_information")):
        if motifs_sitemap(type_motif).fullmatch(nom):
            return famille
    return None


def type_declare(sitemap_origine: str | None) -> str | None:
    """Type annoncé par le nom du sitemap, ou None (autre nom, lien d'accueil, vide)."""
    nom = _nom(sitemap_origine)
    for type_page, type_motif in (("catégorie", "type_categorie"), ("produit", "type_produit"), ("éditorial", "type_editorial")):
        if motifs_sitemap(type_motif).fullmatch(nom):
            return type_page
    return None
