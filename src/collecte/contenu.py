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
    ACHAT, APPEL_ACTION, APPEL_ACTION_MOTS_MAX, AVIS, LIVRAISON, PRIX, RETOURS,
)

SEPARATEUR = " | "  # entre blocs de texte ou titres, dans une cellule du CSV
PART_REPETITION = 0.8  # part des pages (moyenne des sections) à partir de laquelle on retire
PAGES_MIN_REPETITION = 5  # en dessous, trop peu de pages pour parler de répétition
# Un bloc présent sur au moins cette part des pages du site, toutes sections confondues, est un
# bandeau de gabarit (réassurance), pas une information propre à la page.
PART_GABARIT = 0.5

_MOT = re.compile(r"\d+(?:[.,]\d+)+|\w+(?:['’-]\w+)*")
_INVISIBLES = ["title", "script", "style", "noscript", "template", "svg", "iframe", "head", "select"]
_NAVIGATION = (
    "nav, footer, dialog, [role=navigation], [role=contentinfo], [role=search], "
    "[role=dialog], [role=alertdialog], [aria-modal=true]"
)
# Pied de page et navigation sans balise sémantique, reconnus par leur id ou une de leurs
# classes : « footer », « site-footer », « footercontainer », « navbar », « breadcrumb »...
# « card-footer » ou « modal-footer » (pied d'une vignette ou d'une fenêtre) ne sont pas visés,
# ni <html>, <body>, <main>, <article> : leurs classes décrivent la page (« navbar-is-fixed-top »).
_PIED_OU_NAVIGATION = re.compile(
    r"^(?:(?:site|page|main|global)[-_]?)?footer"
    r"|^(?:(?:site|main|top|primary|global)[-_]?)?(?:nav|navbar|navigation)"
    r"(?:[-_]?(?:container|wrapper|wrap|inner|menu|bar|links))?$"
    r"|^(?:breadcrumbs?|fil[-_]?d?[-_]?ariane)$",
    re.I,
)
_JAMAIS_RETIRES = ("html", "body", "main", "article")
_ACTIONS = "a, button, [role=button], input[type=submit], input[type=button]"
_LETTRE = re.compile(r"[^\W\d_]")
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
    offre_principale: bool = False  # bloc qui porte le H1, un prix et une action d'achat
    offres_meme_niveau: int = 0  # plus grand groupe d'offres identiques au même niveau
    offres_nombre: int = 0  # offres distinctes : principale comprise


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


def _libelle(element: Tag) -> str:
    return _espaces(str(element.get("value") or "") if element.name == "input" else element.get_text(" "))


def _contenant(element: Tag, condition) -> Tag | None:
    """Plus petit ancêtre de `element` (lui compris) qui remplit `condition`, hors <body>."""
    for candidat in (element, *element.parents):
        if candidat.name in ("body", "html", "[document]"):
            return None
        if isinstance(candidat, Tag) and condition(candidat):
            return candidat
    return None


def _a_un_prix(element: Tag) -> bool:
    return bool(PRIX.search(element.get_text(" ")))


def _a_un_nom(element: Tag) -> bool:
    """Lien nommé (texte ou image avec alt) ou bouton d'achat : de quoi aller vers l'offre."""
    for lien in element.select("a[href]"):
        if _LETTRE.search(lien.get_text(" ")) or any(i.get("alt") for i in lien.find_all("img")):
            return True
    return any(ACHAT.search(_libelle(e)) for e in element.select(_ACTIONS))


def _les_plus_internes(elements: list[Tag]) -> list[Tag]:
    uniques = list({id(e): e for e in elements}.values())
    return [e for e in uniques if not any(a is not e and e in a.descendants for a in uniques)]


def _offres(soupe: BeautifulSoup) -> tuple[Tag | None, list[Tag], int]:
    """(bloc de l'offre principale ou None, vignettes, plus grand groupe au même niveau).

    Offre : nom + prix + accès à l'achat (bouton d'achat, ou lien vers la fiche dans une
    vignette). L'offre principale est le plus petit bloc qui contient une action d'achat et un
    prix, et qui porte un des H1 de la page (le premier H1 peut être celui d'un menu mobile).
    Les autres offres sont des vignettes : plus petit bloc
    autour d'un prix (ou d'une action d'achat) qui contient aussi un nom. Deux vignettes sont
    au même niveau si elles ont la même balise, les mêmes classes et la même profondeur.
    """
    titres = soupe.find_all("h1")
    achats = [
        c for e in soupe.select(_ACTIONS) if ACHAT.search(_libelle(e))
        if (c := _contenant(e, _a_un_prix)) is not None
    ]
    principale = next(
        (c for c in _les_plus_internes(achats) if any(t in c.descendants for t in titres)), None
    )
    hors_principale = [
        e for e in [*soupe.find_all(string=PRIX), *(a for a in achats)]
        if principale is None or (e is not principale and e not in principale.descendants)
    ]
    vignettes = _les_plus_internes([
        c for e in hors_principale
        if (c := _contenant(e.parent if not isinstance(e, Tag) else e,
                            lambda t: _a_un_nom(t) and _a_un_prix(t))) is not None
        and (principale is None or (c not in principale.descendants and principale not in c.descendants
                                    and c is not principale))
    ])
    groupes = Counter(
        (v.name, tuple(sorted(v.get("class") or [])), sum(1 for _ in v.parents)) for v in vignettes
    )
    return principale, vignettes, max(groupes.values(), default=0)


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
    _retirer(
        e for e in soupe.find_all(True)
        if e.name not in _JAMAIS_RETIRES
        and any(_PIED_OU_NAVIGATION.search(v) for v in [str(e.get("id") or ""), *(e.get("class") or [])])
        and not e.find("h1")
    )
    h1 = [_texte_titre(b) for b in soupe.find_all("h1")]
    h2 = [_texte_titre(b) for b in soupe.find_all("h2")]
    # Bandeau et colonnes du site ; un <header> qui porte le H1 fait partie du contenu.
    _retirer(
        e for e in soupe.find_all(["header", "aside"])
        if not e.find_parent(["main", "article", "section"]) and not e.find("h1")
    )

    # 3. Code retiré du texte et compté à part. Il laisse une coupure : sans elle, les mots
    # situés de part et d'autre formeraient un faux bigramme.
    mots_code = 0
    for e in soupe.find_all(_CODE):
        if not e.decomposed:
            mots_code += len(_MOT.findall(e.get_text(" ")))
            e.insert_before(_COUPURE)
            e.decompose()

    # 4. Offres produit, comptées hors code (« $20 » dans un <pre> n'est pas un prix).
    # Sur une fiche (offre principale), les autres offres sont des encarts de produits
    # associés (« Vous aimerez aussi ») : retirés du texte et des boutons. Sur une grille,
    # les vignettes sont le contenu de la page : gardées.
    principale, vignettes, offres_meme_niveau = _offres(soupe)
    offres_nombre = len(vignettes) + (principale is not None)
    if principale is not None:
        for vignette in vignettes:
            vignette.insert_before(_COUPURE)
        _retirer(vignettes)

    # 5. Boutons et liens d'action.
    appels = []
    for e in soupe.select(_ACTIONS):
        libelle = _libelle(e)
        if APPEL_ACTION.match(libelle) and len(_MOT.findall(libelle)) <= APPEL_ACTION_MOTS_MAX:
            appels.append(libelle)

    # 6. Texte découpé en blocs.
    for e in soupe.find_all(_FRONTIERES):
        e.insert_before(_COUPURE)
        e.insert_after(_COUPURE)
    for lien in soupe.find_all("a"):
        if isinstance(lien.next_sibling, Tag) and lien.next_sibling.name == "a":
            lien.insert_after(" ")  # deux liens collés dans le HTML sont deux mots
    return Page(
        titre_texte, meta_texte, h1, h2, _blocs(soupe), mots_code, appels,
        prix_structure, avis_structures, principale is not None, offres_meme_niveau, offres_nombre,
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


def blocs_gabarit(pages: Iterable[Page], part: float = PART_GABARIT) -> frozenset[str]:
    """Blocs présents sur au moins `part` des pages du site, toutes sections confondues.

    Bandeaux de réassurance (« Livraison gratuite dès 45 € », moyens de paiement), mentions
    de gabarit : ils sont retirés du texte analysé, donc des mots-clés et des signaux
    livraison, retours et avis, qui doivent venir du corps propre à la page.
    """
    pages = list(pages)
    if len(pages) < PAGES_MIN_REPETITION:
        return frozenset()
    presences = Counter(cle for page in pages for cle in {_cle(b) for b in page.blocs})
    return frozenset(cle for cle, n in presences.items() if n / len(pages) >= part)


def _oui_non(valeur: object) -> str:
    return "oui" if valeur else "non"


def compteurs(
    page: Page, repetes: frozenset[str] = frozenset(), gabarit: frozenset[str] = frozenset()
) -> dict[str, str | int]:
    """Colonnes de contenu du CSV pour une page, une fois les blocs répétés retirés.

    `gabarit` (voir `blocs_gabarit`) : blocs répétés sur une grande part du site, retirés comme
    `repetes` du texte, des mots-clés et des signaux livraison, retours, avis.
    Un bouton d'achat n'est jamais retiré comme bloc répété : sur des fiches qui font
    l'essentiel du site, « Ajouter au panier » est sur toutes les pages, et c'est le vrai bouton.
    """
    blocs = [b for b in page.blocs if _cle(b) not in repetes and _cle(b) not in gabarit]
    propres = blocs
    appels = [a for a in page.appels_action if ACHAT.search(a) or _cle(a) not in repetes]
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
        "avis": _oui_non(page.avis_structures or any(map(AVIS.search, propres))),
        "cta_nombre": len(appels),
        "cta": SEPARATEUR.join(dict.fromkeys(appels)),
        "livraison": _oui_non(any(map(LIVRAISON.search, propres))),
        "retours": _oui_non(any(map(RETOURS.search, propres))),
        "offre_principale": _oui_non(page.offre_principale),
        "offres_meme_niveau": page.offres_meme_niveau,
        "offres_nombre": page.offres_nombre,
        "texte": SEPARATEUR.join(blocs),
    }
