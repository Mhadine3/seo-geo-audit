"""Fusion des trois moteurs en une seule liste de sites, sans doublon.

Règle : la position d'un site suit sa source la plus prioritaire (Google > Bing > Brave).
Tous les sites vus sur Google passent donc avant ceux vus seulement sur Bing, eux-mêmes avant
ceux vus seulement sur Brave. Dans une source : meilleur rang, toutes requêtes confondues, puis
nombre de requêtes où le site apparaît, puis ordre alphabétique.
"""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

from ..modeles.classifieur import domaine

SOURCES = ("google", "bing", "brave")
COLONNES = [
    "position", "site", "cercle", "source", "rang", "rang_google", "rang_bing", "rang_brave",
    "requetes", "autres_hotes", "famille",
]
# Chez ces hébergeurs, chaque sous-domaine est un site différent.
_HEBERGEURS = frozenset(
    "github.io myshopify.com wordpress.com blogspot.com wixsite.com webflow.io netlify.app "
    "vercel.app substack.com".split()
)


def _cle(hote: str) -> str:
    base = domaine(f"https://{hote}/")
    return hote.removeprefix("www.") if base in _HEBERGEURS else base


def fusionner(resultats: Iterable[tuple[str, str, int, str]]) -> list[dict]:
    """`resultats` : (source, requête, rang, url). Renvoie un dict par site, déjà classé."""
    sites: dict[str, list[tuple[int, int, str, str]]] = {}
    for source, requete, rang, url in resultats:
        hote = (urlsplit(url).hostname or "").lower()
        if hote:
            sites.setdefault(_cle(hote), []).append((SOURCES.index(source), rang, hote, requete))

    fiches = []
    for cle, vus in sites.items():
        priorite, rang, hote, _ = min(vus)
        hotes = {h for _, _, h, _ in vus}
        # docs.x.com et www.x.com sont le même concurrent : on collecte le site principal s'il
        # est apparu, sinon l'hôte le mieux placé.
        site = next((h for h in (f"www.{cle}", cle) if h in hotes), hote)
        rangs = {s: min((r for p, r, _, _ in vus if p == i), default="")
                 for i, s in enumerate(SOURCES)}
        fiches.append({
            "site": site, "source": SOURCES[priorite], "rang": rang,
            **{f"rang_{s}": r for s, r in rangs.items()},
            "requetes": len({q for _, _, _, q in vus}),
            "autres_hotes": " ".join(sorted(hotes - {site})),
            "_ordre": (priorite, rang, -len({q for p, _, _, q in vus if p == priorite}), cle),
        })
    fiches.sort(key=lambda f: f.pop("_ordre"))
    return [{"position": i, **fiche} for i, fiche in enumerate(fiches, 1)]
