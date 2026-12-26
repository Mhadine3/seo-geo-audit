"""Filtre de langue sur le premier dossier de l'URL.

Un préfixe est reconnu si c'est un code de la liste fermée LANGUES (langues et pays courants),
seul (`/nl/`) ou sous la forme `xx-yy` / `xx_yy` dont les deux parties sont dans la liste
(`/fr-be/`). Un dossier de deux lettres hors de la liste (`/bb/`) n'est pas une langue : l'URL
est gardée. Sont gardées : les URLs sans préfixe reconnu, `/<langue>/` et `/<langue>-<langue>/`
(`/fr/`, `/fr-fr/`). Tout autre préfixe reconnu est exclu, y compris `/fr-be/` et `/be/` :
doublons par pays.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from urllib.parse import urlsplit

TOUTES = "toutes"
LANGUE_DEFAUT = "fr"
# Langues (ISO 639-1) et pays courants qui servent de préfixe de dossier.
LANGUES = frozenset(
    "ar bg bs ca cs cy da de el en es et eu fa fi fr ga gl he hi hr hu hy id is it ja ka ko lt "
    "lv mk ms mt nb nl no pl pt ro ru sk sl sq sr sv th tr uk vi zh "
    "at au be br by ca ch cl cn co cz dk ee fr gb gr hk ie il in jp kr lu ma mc mx my nz pe "
    "ph ru sa se sg tn tw ua uk us za".split()
)
_PREFIXE = re.compile(r"([a-z]{2})(?:[-_]([a-z]{2}))?")


def prefixe(url: str) -> tuple[str, str] | None:
    """(langue, pays) du premier dossier si c'est un préfixe reconnu, sinon None.

    `/nl/x` -> ("nl", "") ; `/fr-be/x` -> ("fr", "be") ; `/bb/x`, `/produits/x`, `/` -> None.
    """
    segments = [s for s in urlsplit(url).path.split("/") if s]
    if not segments:
        return None
    trouve = _PREFIXE.fullmatch(segments[0].lower())
    if not trouve or any(p and p not in LANGUES for p in trouve.groups()):
        return None
    return trouve.group(1), trouve.group(2) or ""


def prefixe_etranger(url: str, langue: str = LANGUE_DEFAUT) -> str:
    """Le préfixe (`/nl/`, `/fr-be/`) qui fait exclure `url`, ou "" si elle est gardée."""
    if langue == TOUTES:
        return ""
    reconnu = prefixe(url)
    if reconnu is None or reconnu in {(langue, ""), (langue, langue)}:
        return ""
    premier = [s for s in urlsplit(url).path.split("/") if s][0].lower()
    return f"/{premier}/"


def filtrer_langue(
    urls: Iterable[str], langue: str = LANGUE_DEFAUT
) -> tuple[list[str], dict[str, int]]:
    """Renvoie (URLs gardées, dans l'ordre ; préfixe exclu -> nombre d'URLs exclues)."""
    gardees: list[str] = []
    exclues: Counter[str] = Counter()
    for url in urls:
        etranger = prefixe_etranger(url, langue)
        if etranger:
            exclues[etranger] += 1
        else:
            gardees.append(url)
    return gardees, dict(sorted(exclues.items()))
