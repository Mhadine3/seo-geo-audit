"""Lecture d'une première page Google ou Bing enregistrée depuis le navigateur.

Aucune requête réseau ici : la page est ouverte et enregistrée par une personne. Voie de
secours quand Apify n'est pas utilisé (pas de APIFY_TOKEN, ou `fusionner --captures`).
Seuls les résultats naturels sont lus : publicités, vidéos et « Autres questions » sont
ignorées.
"""

from __future__ import annotations

import base64
import binascii
import unicodedata
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup

_ENCARTS_GOOGLE = "#tads, #tadsb, #bottomads, [data-initq], .related-question-pair"


class CaptureErreur(ValueError):
    """Fichier qui n'est pas la page de résultats attendue."""


def _cible_google(lien: str) -> str:
    """Lien direct, ou /url?q=<cible>."""
    parties = urlsplit(urljoin("https://www.google.com/", lien))
    if parties.path == "/url" and (parties.hostname or "").startswith("www.google."):
        parametres = parse_qs(parties.query)
        return (parametres.get("q") or parametres.get("url") or [""])[0]
    return lien


def _cible_bing(lien: str) -> str:
    """Bing masque la cible : /ck/a?...&u=a1<adresse en base64 url>."""
    parties = urlsplit(lien)
    if parties.path != "/ck/a":
        return lien
    code = parse_qs(parties.query).get("u", [""])[0][2:]
    try:
        return base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return ""


def _externe(url: str, moteur: str) -> bool:
    hote = urlsplit(url).hostname or ""
    return url.startswith(("http://", "https://")) and f".{moteur}." not in f".{hote}"


def _comparable(texte: str) -> str:
    return " ".join(unicodedata.normalize("NFC", texte).casefold().split())


def lire(html: bytes, moteur: str, requete: str) -> list[str]:
    """URLs des résultats naturels, dans l'ordre de la page."""
    soupe = BeautifulSoup(html, "html.parser")
    titre = _comparable(soupe.title.get_text()) if soupe.title else ""
    if not titre.startswith(_comparable(requete)):
        raise CaptureErreur(f"titre « {titre[:60]} » : ce n'est pas la page de « {requete} »")
    if moteur == "google":
        for encart in soupe.select(_ENCARTS_GOOGLE):
            if not encart.decomposed:
                encart.decompose()
        liens = [a for a in soupe.select("#search a[href]") if a.find("h3")]
        urls = [_cible_google(a["href"]) for a in liens]
    else:
        urls = [_cible_bing(a["href"]) for a in soupe.select("#b_results > li.b_algo h2 a[href]")]
    urls = [url for url in urls if _externe(url, moteur)]
    if not urls:
        raise CaptureErreur("aucun résultat reconnu (vérification anti-robot, ou page modifiée)")
    return urls
