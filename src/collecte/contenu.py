"""Analyse du HTML d'une page : texte visible nettoyé, balises SEO et signaux commerciaux.

Aucun réseau ici. Tout est compté dans le HTML reçu : ce qu'un site n'ajoute qu'en
JavaScript n'est pas vu.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag

from .signaux import (
    APPEL_ACTION, APPEL_ACTION_MOTS_MAX, AVIS, LIVRAISON, PRIX, RETOURS,
)

SEPARATEUR = " | "  # entre blocs de texte ou titres, dans une cellule du CSV
PART_REPETITION = 0.8  # part des pages (moyenne des sections) à partir de laquelle on retire
PAGES_MIN_REPETITION = 5  # en dessous, trop peu de pages pour parler de répétition

_MOT = re.compile(r"\d+(?:[.,]\d+)+|\w+(?:['’-]\w+)*")
_INVISIBLES = ["title", "script", "style", "noscript", "template", "svg", "iframe", "head", "select"]
_NAVIGATION = (
    "nav, footer, dialog, [role=navigation], [role=contentinfo], [role=search], "
    "[role=dialog], [role=alertdialog], [aria-modal=true]"
)
_FRONTIERES = [
    "address", "article", "aside", "blockquote", "br", "button", "caption", "dd", "details",
    "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "label", "legend", "li", "main", "ol", "p", "pre",
    "section", "summary", "table", "td", "th", "tr", "ul",
]
_CODE = ["pre", "code", "kbd", "samp"]
_COUPURE = "\x1e"


@dataclass(frozen=True)
class Page:
    titre: str
    meta_description: str
    h1: list[str]
    h2: list[str]
    blocs: list[str]  # texte visible hors code, un élément par paragraphe, titre, puce...
    mots_code: int  # mots des balises <pre>, <code>, <kbd>, <samp>, comptés à part
    appels_action: list[str]
    prix_structure: bool  # prix déclaré dans les métadonnées (schema.org, Open Graph)
    avis_structures: bool  # avis déclarés dans les métadonnées schema.org


def _espaces(texte: str) -> str:
    return " ".join(texte.split())


def _cle(texte: str) -> str:
    return texte.casefold()


def _retirer(elements: Iterable[Tag]) -> None:
    for element in list(elements):
        if not element.decomposed:
            element.decompose()


def _texte_titre(balise: Tag) -> str:
    """Texte d'un H1/H2 ; à défaut, l'attribut alt de son image (logo)."""
    texte = _espaces(balise.get_text(" "))
    return texte or _espaces(" ".join(i.get("alt") or "" for i in balise.find_all("img")))


def _blocs(soupe: BeautifulSoup) -> list[str]:
    return [b for b in map(_espaces, soupe.get_text("").split(_COUPURE)) if b]


def _donnees_structurees(soupe: BeautifulSoup) -> tuple[bool, bool]:
    """(prix déclaré, avis déclarés) dans JSON-LD, microdonnées et Open Graph."""
    prix = bool(soupe.select_one(
        "[itemprop=price], [itemprop=lowPrice], "
        "meta[property='product:price:amount'], meta[property='og:price:amount']"
    ))
    avis = bool(soupe.select_one("[itemprop=aggregateRating], [itemprop=review]"))
    a_voir: list = []
    for script in soupe.find_all("script", type=re.compile(r"^application/ld\+json", re.I)):
        try:
            a_voir.append(json.loads(script.string or "", strict=False))
        except ValueError:
            continue  # JSON-LD invalide : ignoré, comme le font les moteurs
    while a_voir:
        noeud = a_voir.pop()
        if isinstance(noeud, list):
            a_voir += noeud
        elif isinstance(noeud, dict):
            prix = prix or any(noeud.get(c) not in (None, "") for c in ("price", "lowPrice"))
            avis = avis or any(noeud.get(c) for c in ("aggregateRating", "review"))
            a_voir += noeud.values()
    return prix, avis


def analyser(html: bytes | str, encodage: str | None = None) -> Page:
    options = {"from_encoding": encodage} if isinstance(html, bytes) and encodage else {}
    soupe = BeautifulSoup(html, "html.parser", **options)

    # 1. Métadonnées, avant tout nettoyage.
    titre = soupe.select_one("head > title") or soupe.find("title")
    meta = soupe.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    prix_structure, avis_structures = _donnees_structurees(soupe)
    titre_texte = _espaces(titre.get_text()) if titre else ""
    meta_texte = _espaces(meta.get("content") or "") if meta else ""

    # 2. Retrait de ce qui n'est pas visible, puis des menus et pieds de page.
    _retirer(soupe.find_all(_INVISIBLES))
    _retirer(
        e for e in soupe.find_all(True)
        if (e.has_attr("hidden") and e["hidden"] != "until-found")
        or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", str(e.get("style") or ""), re.I)
    )
    _retirer(soupe.select(_NAVIGATION))
    h1 = [_texte_titre(b) for b in soupe.find_all("h1")]
    h2 = [_texte_titre(b) for b in soupe.find_all("h2")]
    # Bandeau et colonnes du site ; un <header> qui porte le H1 fait partie du contenu.
    _retirer(
        e for e in soupe.find_all(["header", "aside"])
        if not e.find_parent(["main", "article", "section"]) and not e.find("h1")
    )

    # 3. Boutons et liens d'action.
    appels = []
    for e in soupe.select("a, button, [role=button], input[type=submit], input[type=button]"):
        libelle = _espaces(str(e.get("value") or "") if e.name == "input" else e.get_text(" "))
        if APPEL_ACTION.match(libelle) and len(_MOT.findall(libelle)) <= APPEL_ACTION_MOTS_MAX:
            appels.append(libelle)

    # 4. Code retiré du texte et compté à part. Il laisse une coupure : sans elle, les mots
    # situés de part et d'autre formeraient un faux bigramme.
    mots_code = 0
    for e in soupe.find_all(_CODE):
        if not e.decomposed:
            mots_code += len(_MOT.findall(e.get_text(" ")))
            e.insert_before(_COUPURE)
            e.decompose()

    # 5. Texte découpé en blocs.
    for e in soupe.find_all(_FRONTIERES):
        e.insert_before(_COUPURE)
        e.insert_after(_COUPURE)
    for lien in soupe.find_all("a"):
        if isinstance(lien.next_sibling, Tag) and lien.next_sibling.name == "a":
            lien.insert_after(" ")  # deux liens collés dans le HTML sont deux mots
    return Page(
        titre_texte, meta_texte, h1, h2, _blocs(soupe), mots_code, appels,
        prix_structure, avis_structures,
    )


def blocs_repetes(pages: Iterable[tuple[str, Page]]) -> frozenset[str]:
    """Blocs présents sur tout le site (menus sans balise <nav>, bandeaux, newsletter).

    `pages` : couples (section, page). La part est calculée par section, puis moyennée :
    un bloc commun à toutes les fiches produit mais absent du blog est donc conservé,
    même si les produits forment l'essentiel du site.
    """
    total: Counter[str] = Counter()
    presences: dict[str, Counter[str]] = defaultdict(Counter)
    for section, page in pages:
        total[section] += 1
        for cle in {_cle(b) for b in (*page.blocs, *page.appels_action)}:
            presences[cle][section] += 1
    if sum(total.values()) < PAGES_MIN_REPETITION:
        return frozenset()
    return frozenset(
        cle for cle, par_section in presences.items()
        if sum(n / total[s] for s, n in par_section.items()) / len(total) >= PART_REPETITION
    )


def _oui_non(valeur: object) -> str:
    return "oui" if valeur else "non"


def compteurs(page: Page, repetes: frozenset[str] = frozenset()) -> dict[str, str | int]:
    """Colonnes de contenu du CSV pour une page, une fois les blocs répétés retirés."""
    blocs = [b for b in page.blocs if _cle(b) not in repetes]
    appels = [a for a in page.appels_action if _cle(a) not in repetes]
    montants = sum(len(PRIX.findall(b)) for b in blocs)
    return {
        "titre": page.titre,
        "meta_description": page.meta_description,
        "h1_nombre": len(page.h1),
        "h1": SEPARATEUR.join(page.h1),
        "h2_nombre": len(page.h2),
        "h2": SEPARATEUR.join(page.h2),
        "mots": sum(len(_MOT.findall(b)) for b in blocs),
        "mots_code": page.mots_code,
        "prix": _oui_non(montants or page.prix_structure),
        "montants_nombre": montants,
        "avis": _oui_non(page.avis_structures or any(map(AVIS.search, blocs))),
        "cta_nombre": len(appels),
        "cta": SEPARATEUR.join(dict.fromkeys(appels)),
        "livraison": _oui_non(any(map(LIVRAISON.search, blocs))),
        "retours": _oui_non(any(map(RETOURS.search, blocs))),
        "texte": SEPARATEUR.join(blocs),
    }
