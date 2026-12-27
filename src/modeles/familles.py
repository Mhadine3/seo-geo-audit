"""Quatre familles de pages pour la comparaison : produit, catégorie, éditorial, information.

« Information » réunit service, autre et accueil. Le modèle ne décide pas ici : une page que
rien de sûr ne classe est « indéterminée », comptée et affichée, jamais devinée. `type_de_page`
et les colonnes `type_*` ne sont pas modifiés ; deux colonnes s'ajoutent, `famille` et
`famille_source` (« gabarit », « sitemap », « structure », « règle ») ; `plateforme` et `gabarit` s'y
ajoutent quand le HTML archivé est lu.

Plateforme reconnue (profils dans `src/plateformes/`) : le gabarit de la page, lu dans le HTML
archivé (classe de `<body>`, ou suffixe d'adresse pour Oxatis), a une force. Un gabarit **fort** (produit,
catégorie, article, blog, contact, plan du site, recherche, panier : il dit ce que la page contient) décide
en premier ; un gabarit **faible** (`page`, `home`, `page-cms`, `page-index`, `template-page`,
`template-index` : « page écrite à la main ») décide en dernier, juste avant « indéterminée ». Source
« gabarit » dans les deux cas. Plateforme inconnue : aucune ligne ne change, l'ordre est celui d'avant les profils.

La première ligne qui s'applique décide :
  0. plateforme reconnue et gabarit fort : la famille du gabarit ;
  1. `type_source` = sitemap : le type déclaré ;
  2. premier dossier `blog` ou `blogs`, ou sitemap `category-sitemap.xml` : éditorial ;
  3. `type_source` = règle : produit, catégorie, éditorial ; service, autre, accueil : information ;
  4. sitemap de pages (`page-sitemap`, `wp-sitemap-posts-page-N`, `sitemap_pages_N`), premier
     dossier `pages`, `policies`, `search`, ou `/content/N-…` : information ;
  5. site PrestaShop (au moins 20 adresses `/dossier/N-nom.html`) et adresse `/N-nom` sans autre
     dossier ni `.html` : catégorie ;
  6. suffixe PowerBoutique `-c2xN` (produit), `-c102xN` (catégorie), `-c1200xN` (éditorial) ;
  7. plateforme reconnue et gabarit faible : la famille du gabarit ;
  8. sinon : indéterminée.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from urllib.parse import unquote, urlsplit

from ..plateformes.profils import (
    FAIBLE, FORT, INCONNUE, dossiers_editorial, dossiers_information, profils, suffixes_adresse,
)
from .regles import _segments
from .sitemaps import structure_declaree

FAMILLES = ("produit", "catégorie", "éditorial", "information")
INDETERMINEE = "indéterminée"
_VERS_FAMILLE = {
    "produit": "produit", "catégorie": "catégorie", "éditorial": "éditorial",
    "service": "information", "autre": "information", "accueil": "information",
}


def _prestashop():
    """Motifs d'adresse de PrestaShop, lus dans son profil."""
    p = profils()["prestashop"]
    return re.compile(p.fiche_produit, re.IGNORECASE), re.compile(p.categorie), p.seuil_fiches, p.dossier_numero_information


def contexte_site(urls: Iterable[str], plateforme: str = INCONNUE) -> dict:
    """Ce que le site dit de lui : CMS lu dans les adresses (PrestaShop : au moins 20 /dossier/N-nom.html)
    et plateforme reconnue dans le HTML (« inconnue » sans archive)."""
    fiche, _, seuil, _ = _prestashop()
    n = sum(bool(fiche.fullmatch(urlsplit(u).path)) for u in urls)
    return {"prestashop": n >= seuil, "plateforme": plateforme}


def famille_declaree_par_sitemap(page: Mapping[str, str]) -> str:
    """La famille que le sitemap d'origine déclare, ou « »."""
    if page.get("type_source", "") == "sitemap" and page.get("type_de_page", "") in FAMILLES:
        return page["type_de_page"]
    return structure_declaree(page.get("sitemap_origine")) or ""


def famille(page: Mapping[str, str], contexte: Mapping) -> tuple[str, str]:
    """(famille, source) d'une page analysée : `url`, `type_de_page`, `type_source`, `sitemap_origine`,
    `gabarit_famille` et `gabarit_force` (ce que donne le gabarit, quand la plateforme est reconnue)."""
    par_gabarit = (
        page.get("gabarit_famille") if contexte.get("plateforme", INCONNUE) != INCONNUE
        and page.get("gabarit_famille") in FAMILLES else ""
    )
    if par_gabarit and page.get("gabarit_force") == FORT:
        return par_gabarit, "gabarit"
    source, type_page = page.get("type_source", ""), page.get("type_de_page", "")
    if source == "sitemap" and type_page in FAMILLES:
        return type_page, "sitemap"
    segments = _segments(page["url"])
    structure = structure_declaree(page.get("sitemap_origine"))
    if (segments and segments[0] in dossiers_editorial()) or structure == "éditorial":
        return "éditorial", "structure"
    if source == "règle" and type_page in _VERS_FAMILLE:
        return _VERS_FAMILLE[type_page], "règle"
    _, categorie, _, dossier_numero = _prestashop()
    if (structure == "information" or (segments and segments[0] in dossiers_information())
            or (len(segments) == 2 and segments[0] == dossier_numero and segments[1][:1].isdigit())):
        return "information", "structure"
    chemin = unquote(urlsplit(page["url"]).path)
    if (contexte.get("prestashop") and len(segments) == 1 and not chemin.lower().endswith(".html")
            and categorie.fullmatch(segments[0])):
        return "catégorie", "structure"
    if segments:
        for motif, type_pb, _ in suffixes_adresse():
            if motif.search(segments[-1]):
                return type_pb, "structure"
    if par_gabarit and page.get("gabarit_force") == FAIBLE:  # en dernier : rien d'autre n'a décidé
        return par_gabarit, "gabarit"
    return INDETERMINEE, ""
