"""Page de vérification anti-robot servie en HTTP 200 à la place du contenu.

Une telle page n'est jamais analysée : le site est considéré comme bloquant et la collecte
s'arrête, sans aucun contournement (ni autre User-Agent, ni attente, ni nouvel essai).

Signatures retenues : propres aux pages de blocage, absentes des pages normales qui chargent
seulement un script de protection (Cloudflare, DataDome…) ou un reCAPTCHA de formulaire.
"""

from __future__ import annotations

import re

# Titre exact de la page de blocage (casse et espaces ignorés).
_TITRES = {
    "just a moment...": "Cloudflare",
    "just a moment…": "Cloudflare",
    "un instant...": "Cloudflare",
    "un instant…": "Cloudflare",
    "attention required! | cloudflare": "Cloudflare",
    "pardon our interruption": "Imperva",
    "access denied": "page « Access Denied »",
}
# Marqueurs présents seulement dans la page de blocage.
_MARQUEURS = {
    "window._cf_chl_opt": "Cloudflare",
    "cf-browser-verification": "Cloudflare",
    "geo.captcha-delivery.com": "DataDome",
    "ct.captcha-delivery.com": "DataDome",
    'id="px-captcha"': "PerimeterX",
    "/.well-known/sgcaptcha/": "SiteGround",
}
_INCAPSULA = ("_incapsula_resource", 'id="main-iframe"')  # les deux ensemble
_TITRE = re.compile(rb"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
LIBELLE = "vérification anti-robot"


def verification_anti_robot(corps: bytes) -> str:
    """Nom de la protection reconnue, ou "" pour une page ordinaire."""
    titre = _TITRE.search(corps[:65536])
    if titre:
        texte = " ".join(titre.group(1).decode("utf-8", errors="replace").split()).casefold()
        if texte in _TITRES:
            return _TITRES[texte]
    bas = corps.decode("utf-8", errors="replace").casefold()
    for marqueur, nom in _MARQUEURS.items():
        if marqueur in bas:
            return nom
    if all(m in bas for m in _INCAPSULA):
        return "Imperva"
    return ""
