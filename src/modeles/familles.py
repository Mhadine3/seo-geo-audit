"""Quatre familles de pages pour la comparaison : produit, catégorie, éditorial, information.

« Information » réunit service, autre et accueil. Le modèle ne décide pas ici : une page que
rien de sûr ne classe est « indéterminée », comptée et affichée, jamais devinée. `type_de_page`
et les colonnes `type_*` ne sont pas modifiés ; deux colonnes s'ajoutent, `famille` et
`famille_source` (« sitemap », « structure », « règle »).

La première ligne qui s'applique décide :
  1. `type_source` = sitemap : le type déclaré ;
  2. premier dossier `blog` ou `blogs`, ou sitemap `category-sitemap.xml` : éditorial ;
  3. `type_source` = règle : produit, catégorie, éditorial ; service, autre, accueil : information ;
  4. sitemap de pages (`page-sitemap`, `wp-sitemap-posts-page-N`, `sitemap_pages_N`), premier
     dossier `pages`, `policies`, `search`, ou `/content/N-…` : information ;
  5. site PrestaShop (au moins 20 adresses `/dossier/N-nom.html`) et adresse `/N-nom` sans autre
     dossier ni `.html` : catégorie ;
  6. suffixe PowerBoutique `-c2xN` (produit), `-c102xN` (catégorie), `-c1200xN` (éditorial) ;
  7. sinon : indéterminée.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from urllib.parse import unquote, urlsplit

from .regles import _segments
from .sitemaps import structure_declaree

FAMILLES = ("produit", "catégorie", "éditorial", "information")
INDETERMINEE = "indéterminée"
PRESTASHOP_MIN = 20  # adresses /dossier/N-nom.html nécessaires pour reconnaître PrestaShop

_PRESTASHOP = re.compile(r"/(?:[a-z]{2}(?:[-_][a-z]{2})?/)?[^/]+/\d+-[^/]+\.html", re.IGNORECASE)
_CATEGORIE_PRESTASHOP = re.compile(r"\d+-[^/.]+")
_DOSSIERS_INFORMATION = frozenset({"pages", "policies", "search"})
_POWERBOUTIQUE = (  # le plus long motif d'abord : « -c2x » ne doit pas lire « -c102x »
    (re.compile(r"-c1200x\d+$"), "éditorial"),
    (re.compile(r"-c102x\d+$"), "catégorie"),
    (re.compile(r"-c2x\d+$"), "produit"),
)
_VERS_FAMILLE = {
    "produit": "produit", "catégorie": "catégorie", "éditorial": "éditorial",
    "service": "information", "autre": "information", "accueil": "information",
}


def contexte_site(urls: Iterable[str]) -> dict[str, bool]:
    """Ce que les adresses du site disent de son CMS (PrestaShop : au moins 20 /dossier/N-nom.html)."""
    n = sum(bool(_PRESTASHOP.fullmatch(urlsplit(u).path)) for u in urls)
    return {"prestashop": n >= PRESTASHOP_MIN}


def famille(page: Mapping[str, str], contexte: Mapping[str, bool]) -> tuple[str, str]:
    """(famille, source) d'une page analysée : `url`, `type_de_page`, `type_source`, `sitemap_origine`."""
    source, type_page = page.get("type_source", ""), page.get("type_de_page", "")
    if source == "sitemap" and type_page in FAMILLES:
        return type_page, "sitemap"
    segments = _segments(page["url"])
    structure = structure_declaree(page.get("sitemap_origine"))
    if (segments and segments[0] in ("blog", "blogs")) or structure == "éditorial":
        return "éditorial", "structure"
    if source == "règle" and type_page in _VERS_FAMILLE:
        return _VERS_FAMILLE[type_page], "règle"
    if (structure == "information" or (segments and segments[0] in _DOSSIERS_INFORMATION)
            or (len(segments) == 2 and segments[0] == "content" and segments[1][:1].isdigit())):
        return "information", "structure"
    chemin = unquote(urlsplit(page["url"]).path)
    if (contexte.get("prestashop") and len(segments) == 1 and not chemin.lower().endswith(".html")
            and _CATEGORIE_PRESTASHOP.fullmatch(segments[0])):
        return "catégorie", "structure"
    if segments:
        for motif, type_pb in _POWERBOUTIQUE:
            if motif.search(segments[-1]):
                return type_pb, "structure"
    return INDETERMINEE, ""
