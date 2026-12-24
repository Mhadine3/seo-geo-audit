"""Règles d'étiquetage du type de page. Elles fournissent les étiquettes d'entraînement.

Elles lisent uniquement l'URL et les compteurs du CSV de l'étape 2, dans cet ordre ; la
première qui s'applique l'emporte. Aucune ne s'applique : la page n'est PAS étiquetée
(None), donc pas utilisée pour l'entraînement. « autre » est une étiquette positive
(forum, documentation, pages utilitaires), jamais un choix par défaut.

  1. accueil    URL racine, avec ou sans langue (/, /fr/, /index.html), sans paramètre
                (hors suivi publicitaire : utm_*, gclid, srsltid...).
  2. autre      Dossier de forum, de documentation ou page utilitaire (contact, mentions
                légales, CGV, compte, panier...).
  3. produit    a) dossier produit suivi d'un nom (/products/x, /p/x, /dp/x)
                   ET (un prix OU un bouton d'achat) ;
                b) ou, quelle que soit l'URL sauf dossier de catégorie, éditorial ou service :
                   bouton d'achat ET prix ET au plus MONTANTS_PRODUIT_MAX montants affichés.
  4. catégorie  a) dossier de catégorie (/collections/x, /category/x, /c/x) ;
                b) ou index d'un dossier éditorial ou produit (/blog/, /news, /products) ;
                c) ou au moins MONTANTS_CATEGORIE_MIN montants, avec au plus
                   MOTS_PAR_MONTANT_MAX mots par montant (une grille de prix, pas un article),
                   hors dossier éditorial.
  5. éditorial  Dossier éditorial (/blog/x) ou date (/2025/03/) dans l'URL
                ET au moins MOTS_EDITORIAL_MIN mots ET aucun bouton d'achat.
  6. service    Jamais avec un bouton d'achat, et :
                a) dossier ou page de service, solution, tarifs ;
                b) ou mot de service dans le nom de la page (/conseil-seo-services,
                   /platform), nom de MOTS_NOM_SERVICE_MAX mots au plus ;
                c) ou page courte (MOTS_SERVICE_MAX mots, 2 dossiers au plus, nom sans allure de
                   titre d'article) avec au moins 2 boutons dont un de prise de contact,
                   devis, démo, essai ou inscription.
                b) et c) sont moins sûres que a) : sur les pages de mise au point sans autre
                règle, 30 sur 55 étaient bien des pages de service.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from urllib.parse import unquote, urlsplit

TYPES = ("produit", "catégorie", "éditorial", "accueil", "service", "autre")

MONTANTS_PRODUIT_MAX = 10
MONTANTS_CATEGORIE_MIN = 15
MOTS_PAR_MONTANT_MAX = 40
MOTS_EDITORIAL_MIN = 300
MOTS_NOM_SERVICE_MAX = 5
MOTS_SERVICE_MAX = 1500

_AUTRE = frozenset(
    # forums
    "forum forums thread threads questions viewtopic showthread "
    # documentation
    "doc docs documentation api reference manual wiki".split()
)
_UTILITAIRE = frozenset(  # en dernière position seulement : /terms/d/x est un glossaire
    "contact contact-us contactez-nous nous-contacter faq login signin register account "
    "mon-compte compte cart panier checkout privacy privacy-policy terms legal cgv cgu "
    "mentions-legales politique-de-confidentialite cookies".split()
)
_PRODUIT = frozenset("product products produit produits p dp item itm".split())
_CATEGORIE = frozenset(
    "collection collections category categories categorie catégorie product-category "
    "categorie-produit c cat browse shop boutique rayon rayons tag tags".split()
)
_EDITORIAL = frozenset(
    "blog blogs article articles news post posts actualite actualites actualité actualités actu "
    "story stories insights magazine journal guides conseils".split()
)
_SERVICE = frozenset(
    "service services nos-services prestations solution solutions what-we-do expertise "
    "expertises pricing tarifs offres fonctionnalites".split()
)
_NOM_SERVICE = frozenset(
    "service services solution solutions platform software agency agence feature features "
    "consulting use-cases programs plans prestation prestations".split()
)
_PRISE_DE_CONTACT = re.compile(
    r"contact|quote|demo|devis|get started|start (?:your |a )?(?:free )?trial|free trial|request"
    r"|schedule|talk to|sign up|book (?:a|an|now|your)|rendez-vous|inscri", re.I
)
_ACHAT = re.compile(
    r"ajoute[rz]? au panier|achete[rz]|achète|add to (?:cart|bag|basket)|buy (?:now|it now)", re.I
)
_SUIVI = re.compile(r"(?:utm_\w+|gclid|fbclid|msclkid|srsltid)=")
_LOCALE = re.compile(r"[a-z]{2}([-_][a-z]{2})?", re.I)
_EXTENSION = re.compile(r"\.(?:html?|php|aspx?|jsp)$")
_ANNEE = re.compile(r"(?:19|20)\d{2}")


def _segments(url: str) -> list[str]:
    segments = [
        _EXTENSION.sub("", s) for s in unquote(urlsplit(url).path).lower().split("/") if s
    ]
    return segments[1:] if segments and _LOCALE.fullmatch(segments[0]) else segments


def est_accueil(url: str) -> bool:
    segments = _segments(url)
    parametres = [p for p in urlsplit(url).query.split("&") if p and not _SUIVI.match(p)]
    return not parametres and (not segments or segments in (["index"], ["home"], ["accueil"]))


def etiqueter(page: Mapping[str, str]) -> str | None:
    """Type donné par les règles à une ligne du CSV de l'étape 2, ou None."""
    segments = _segments(page["url"])
    dossiers = set(segments[:-1])  # suivis d'autre chose
    dernier = segments[-1] if segments else ""
    mots, montants = int(page["mots"]), int(page["montants_nombre"])
    prix = page["prix"] == "oui"
    achat = bool(_ACHAT.search(page["cta"]))

    if est_accueil(page["url"]):
        return "accueil"
    sujet_discourse = "t" in dossiers and dernier.isdecimal()  # /t/titre-du-sujet/1234
    if _AUTRE & set(segments) or dernier in _UTILITAIRE or sujet_discourse:
        return "autre"
    if dossiers & _PRODUIT and (prix or achat):
        return "produit"
    autre_dossier = set(segments) & (_CATEGORIE | _EDITORIAL | _SERVICE)
    if achat and prix and montants <= MONTANTS_PRODUIT_MAX and not autre_dossier:
        return "produit"
    if set(segments) & _CATEGORIE or dernier in _EDITORIAL | _PRODUIT:
        return "catégorie"
    editorial = dossiers & _EDITORIAL or any(_ANNEE.fullmatch(s) for s in segments[:-1])
    grille = montants >= MONTANTS_CATEGORIE_MIN and mots <= MOTS_PAR_MONTANT_MAX * montants
    if grille and not editorial:
        return "catégorie"
    if editorial and mots >= MOTS_EDITORIAL_MIN and not achat:
        return "éditorial"
    if achat:
        return None
    if set(segments) & _SERVICE:
        return "service"
    mots_du_nom = dernier.split("-")
    if len(mots_du_nom) <= MOTS_NOM_SERVICE_MAX and _NOM_SERVICE & {*mots_du_nom, *segments}:
        return "service"
    contact = int(page["cta_nombre"]) >= 2 and _PRISE_DE_CONTACT.search(page["cta"])
    if contact and mots < MOTS_SERVICE_MAX and len(segments) <= 2 and len(mots_du_nom) <= 4:
        return "service"
    return None
