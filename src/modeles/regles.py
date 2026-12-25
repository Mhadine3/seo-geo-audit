"""Règles d'étiquetage du type de page. Elles fournissent les étiquettes d'entraînement.

Elles lisent uniquement l'URL et les compteurs du CSV de l'étape 2, dans cet ordre ; la
première qui s'applique l'emporte. Aucune ne s'applique : la page n'est PAS étiquetée
(None), donc pas utilisée pour l'entraînement. « autre » est une étiquette positive
(forum, documentation, pages utilitaires), jamais un choix par défaut.

  1. accueil    URL racine, avec ou sans langue (/, /fr/, /index.html), sans paramètre
                (hors suivi publicitaire : utm_*, gclid, srsltid...).
  2. autre      Dossier de forum, de documentation ou page utilitaire (contact, mentions
                légales, CGV, compte, panier...). Le nom de la page est aussi découpé (tirets,
                majuscules, identifiant numérique, extension) : un nom fait uniquement de mots
                utilitaires (/PBUserLogin.asp, /panier, /error-404, /sign-up) est « autre ».
  3. produit    a) dossier produit suivi d'un nom (/products/x, /p/x, /dp/x)
                   ET (un prix OU un bouton d'achat) ;
                b) ou, quelle que soit l'URL sauf dossier de catégorie, éditorial ou service :
                   une offre principale (le bloc du H1 porte un prix et une action d'achat),
                   même entourée de suggestions.
  4. catégorie  a) dossier de catégorie (/collections/x, /category/x, /c/x) ;
                b) ou index d'un dossier éditorial ou produit (/blog/, /news, /products) ;
                c) ou, sans offre principale, au moins OFFRES_CATEGORIE_MIN offres au même
                   niveau (nom + prix + accès à l'achat), avec au plus MOTS_PAR_OFFRE_MAX mots
                   par offre (une grille, pas un article qui cite des produits), hors dossier
                   éditorial ou service. Les montants seuls ne décident plus.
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

from ..collecte.signaux import ACHAT

TYPES = ("produit", "catégorie", "éditorial", "accueil", "service", "autre")

OFFRES_CATEGORIE_MIN = 2
MOTS_PAR_OFFRE_MAX = 100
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
# Nom de page utilitaire : tous ses mots dans _MOTS_UTILITAIRES, dont au moins un de _CLES_UTILITAIRES.
_CLES_UTILITAIRES = frozenset(
    "login logon signin connexion connecter identification account compte register registration "
    "signup inscription inscrire subscribe newsletter cart panier basket checkout shoppingcart "
    "error erreur errors 404 500 notfound introuvable".split()
)
_MOTS_UTILITAIRES = _CLES_UTILITAIRES | frozenset(
    "sign up in out log user users member membre client mon my your votre se shopping page not found "
    "browser create creer new nouveau".split()
)
_DECOUPE_NOM = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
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
_SUIVI = re.compile(r"(?:utm_\w+|gclid|fbclid|msclkid|srsltid)=")
_LOCALE = re.compile(r"[a-z]{2}([-_][a-z]{2})?", re.I)
_EXTENSION = re.compile(r"\.(?:html?|php|aspx?|jsp)$")
_ANNEE = re.compile(r"(?:19|20)\d{2}")


def _segments(url: str) -> list[str]:
    segments = [
        _EXTENSION.sub("", s) for s in unquote(urlsplit(url).path).lower().split("/") if s
    ]
    return segments[1:] if segments and _LOCALE.fullmatch(segments[0]) else segments


def nom_utilitaire(url: str) -> bool:
    """Nom de page fait uniquement de mots utilitaires : /PBShoppingCart.asp, /mon-compte."""
    chemin = [s for s in unquote(urlsplit(url).path).split("/") if s]
    if not chemin:
        return False
    nom = _EXTENSION.sub("", chemin[-1].lower() if chemin[-1].isupper() else chemin[-1])
    mots = [m.lower() for m in _DECOUPE_NOM.findall(nom)]
    mots = [m for m in mots if len(m) > 2 or m in _MOTS_UTILITAIRES]
    if mots and mots[0].isdecimal() and len(mots) > 1:
        mots = mots[1:]  # identifiant en tête : /12-panier
    cles = _CLES_UTILITAIRES & {*mots, "".join(mots)}  # « sign-up » -> signup
    return bool(mots) and set(mots) <= _MOTS_UTILITAIRES and bool(cles)


def est_accueil(url: str) -> bool:
    segments = _segments(url)
    parametres = [p for p in urlsplit(url).query.split("&") if p and not _SUIVI.match(p)]
    return not parametres and (not segments or segments in (["index"], ["home"], ["accueil"]))


def etiqueter(page: Mapping[str, str]) -> str | None:
    """Type donné par les règles à une ligne du CSV de l'étape 2, ou None."""
    segments = _segments(page["url"])
    dossiers = set(segments[:-1])  # suivis d'autre chose
    dernier = segments[-1] if segments else ""
    mots = int(page["mots"])
    prix = page["prix"] == "oui"
    achat = bool(ACHAT.search(page["cta"]))
    principale = page.get("offre_principale") == "oui"
    meme_niveau = int(page.get("offres_meme_niveau") or 0)

    if est_accueil(page["url"]):
        return "accueil"
    sujet_discourse = "t" in dossiers and dernier.isdecimal()  # /t/titre-du-sujet/1234
    if _AUTRE & set(segments) or dernier in _UTILITAIRE or sujet_discourse or nom_utilitaire(page["url"]):
        return "autre"
    if dossiers & _PRODUIT and (prix or achat):
        return "produit"
    autre_dossier = set(segments) & (_CATEGORIE | _EDITORIAL | _SERVICE)
    if principale and not autre_dossier:
        return "produit"
    if set(segments) & _CATEGORIE or dernier in _EDITORIAL | _PRODUIT:
        return "catégorie"
    editorial = dossiers & _EDITORIAL or any(_ANNEE.fullmatch(s) for s in segments[:-1])
    grille = meme_niveau >= OFFRES_CATEGORIE_MIN and mots <= MOTS_PAR_OFFRE_MAX * meme_niveau
    if grille and not principale and not editorial and not set(segments) & _SERVICE:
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
