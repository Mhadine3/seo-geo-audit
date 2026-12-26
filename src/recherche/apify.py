"""Première page de Google et de Bing par l'API Apify. Clé lue dans APIFY_TOKEN, jamais écrite.

Ce sont les robots d'Apify, pas ce code, qui ouvrent Google et Bing : ce module n'envoie de
requête qu'à api.apify.com. Acteurs utilisés, schémas d'entrée relevés le 26/12/2026 :
- Google : apify/google-search-scraper (gl = pays, hl = langue de l'interface) ;
- Bing : tri_angle/bing-search-scraper (marché langue-PAYS, par exemple fr-FR).
Seuls les résultats naturels (`organicResults`, type « organic ») sont gardés, dans l'ordre de
la page.
"""

from __future__ import annotations

import requests

ADRESSE = "https://api.apify.com/v2/acts/{acteur}/run-sync-get-dataset-items"
ACTEURS = {"google": "apify~google-search-scraper", "bing": "tri_angle~bing-search-scraper"}
DELAI_MAX = 300  # secondes : au-delà, Apify répond 408 sur cet appel synchrone


class ApifyErreur(RuntimeError):
    pass


def _entree(moteur: str, requetes: list[str], langue: str, pays: str) -> dict:
    """Mêmes réglages que les liens donnés pour les captures manuelles (hl/gl, setlang/cc)."""
    commun = {"queries": "\n".join(requetes), "maxPagesPerQuery": 1, "saveHtml": False}
    if moteur == "google":
        return {**commun, "countryCode": pays.lower(), "languageCode": langue,
                "mobileResults": False, "saveHtmlToKeyValueStore": False}
    return {**commun, "marketCode": f"{langue}-{pays.upper()}", "languageCode": langue}


def _comparable(texte: str) -> str:
    return " ".join(texte.casefold().split())


def chercher(moteur: str, requetes: list[str], cle: str, langue: str,
             pays: str) -> tuple[dict[str, list[str]], list[dict]]:
    """requête -> URLs des résultats naturels dans l'ordre, et les éléments bruts d'Apify."""
    try:
        reponse = requests.post(
            ADRESSE.format(acteur=ACTEURS[moteur]),
            headers={"Authorization": f"Bearer {cle}"},
            params={"timeout": DELAI_MAX},
            json=_entree(moteur, requetes, langue, pays),
            timeout=DELAI_MAX + 30,
        )
        reponse.raise_for_status()
        elements = reponse.json()
    except requests.HTTPError as erreur:
        raise ApifyErreur(f"{moteur} : HTTP {erreur.response.status_code}") from None
    except (requests.RequestException, ValueError) as erreur:
        raise ApifyErreur(f"{moteur} : {type(erreur).__name__}") from None
    if not isinstance(elements, list):
        raise ApifyErreur(f"{moteur} : réponse inattendue")

    demandees = {_comparable(r): r for r in requetes}
    resultats: dict[str, list[str]] = {}
    for element in elements:
        recherche = element.get("searchQuery") or {}
        requete = demandees.get(_comparable(recherche.get("term") or ""))
        if requete is None or recherche.get("page", 1) != 1:
            continue
        # Ordre de la page, comme pour une capture ; le rang est recalculé à la fusion.
        resultats[requete] = [r["url"] for r in element.get("organicResults") or []
                              if r.get("type", "organic") == "organic" and r.get("url")]
    return resultats, elements
