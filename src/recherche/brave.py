"""Première page de Brave par son API officielle. Clé lue dans BRAVE_API_KEY, jamais écrite.

Les conditions de Brave interdisent de stocker les résultats sans forfait qui l'autorise :
seuls l'adresse du site et son rang sont utilisés, jamais les titres ni les extraits.
"""

from __future__ import annotations

import time

import requests

ADRESSE = "https://api.search.brave.com/res/v1/web/search"
PAR_PAGE = 10  # comme une première page de Google ou de Bing
DELAI = 1.1  # secondes entre deux requêtes


class BraveErreur(RuntimeError):
    pass


def chercher(requetes: list[str], cle: str, langue: str, pays: str) -> dict[str, list[str]]:
    """requête -> URLs dans l'ordre."""
    resultats = {}
    for rang, requete in enumerate(requetes):
        if rang:
            time.sleep(DELAI)
        try:
            reponse = requests.get(
                ADRESSE,
                headers={"X-Subscription-Token": cle, "Accept": "application/json"},
                params={"q": requete, "count": PAR_PAGE, "search_lang": langue, "country": pays},
                timeout=20,
            )
            reponse.raise_for_status()
            trouves = (reponse.json().get("web") or {}).get("results") or []
        except requests.HTTPError as erreur:
            raise BraveErreur(f"HTTP {erreur.response.status_code}") from None
        except (requests.RequestException, ValueError) as erreur:
            raise BraveErreur(type(erreur).__name__) from None
        resultats[requete] = [r["url"] for r in trouves if r.get("url")][:PAR_PAGE]
    return resultats
