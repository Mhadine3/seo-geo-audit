"""Lecture de robots.txt selon la RFC 9309 (jokers `*` et `$`, règle la plus longue).

`urllib.robotparser` n'est pas utilisé : il ne gère pas les jokers sur toutes les
versions de Python, alors qu'ils sont très courants sur les sites e-commerce.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from requests.utils import requote_uri


@dataclass
class _Groupe:
    regles: list[tuple[bool, str]] = field(default_factory=list)  # (autorisé, motif)
    crawl_delay: float | None = None


def _correspond(motif: str, chemin: str) -> bool:
    """Teste un motif robots.txt sur un chemin, sans regex (temps linéaire)."""
    ancre = motif.endswith("$")
    morceaux = (motif[:-1] if ancre else motif).split("*")
    if not chemin.startswith(morceaux[0]):
        return False
    position = len(morceaux[0])
    if len(morceaux) == 1:
        return not ancre or position == len(chemin)
    milieu, dernier = morceaux[1:-1], morceaux[-1]
    for morceau in milieu:
        trouve = chemin.find(morceau, position)
        if trouve < 0:
            return False
        position = trouve + len(morceau)
    if ancre:
        return chemin.endswith(dernier) and len(chemin) - len(dernier) >= position
    return chemin.find(dernier, position) >= 0


class Robots:
    """Règles applicables à un agent donné."""

    def __init__(self, texte: str, agent: str):
        self.sitemaps: list[str] = []
        self._injoignable = ""
        groupes: dict[str, _Groupe] = {}
        agents: list[str] = []
        entete = False  # vrai tant qu'on lit des lignes User-agent consécutives

        for ligne in texte.lstrip("\ufeff").splitlines():
            cle, separateur, valeur = ligne.split("#", 1)[0].partition(":")
            if not separateur:
                continue
            cle, valeur = cle.strip().lower(), valeur.strip()
            if cle == "sitemap":
                if valeur:
                    self.sitemaps.append(valeur)
            elif cle == "user-agent":
                if not entete:
                    agents = []
                entete = True
                agents.append(valeur.lower())
                groupes.setdefault(valeur.lower(), _Groupe())
            elif cle in ("allow", "disallow", "crawl-delay"):
                entete = False
                for nom in agents:
                    if cle == "crawl-delay":
                        try:
                            groupes[nom].crawl_delay = max(0.0, float(valeur))
                        except ValueError:
                            pass
                    elif valeur:
                        groupes[nom].regles.append((cle == "allow", requote_uri(valeur)))

        self._groupe = groupes.get(agent.lower()) or groupes.get("*") or _Groupe()

    @classmethod
    def interdit_tout(cls, cause: str) -> Robots:
        """robots.txt injoignable (5xx, réseau) : la RFC impose de ne rien collecter."""
        robots = cls("", "")
        robots._injoignable = cause
        return robots

    @property
    def crawl_delay(self) -> float | None:
        return self._groupe.crawl_delay

    @property
    def motif_refus(self) -> str:
        if self._injoignable:
            return f"robots.txt injoignable ({self._injoignable})"
        return "interdit par robots.txt"

    def autorise(self, url: str) -> bool:
        if self._injoignable:
            return False
        parties = urlsplit(requote_uri(url))
        chemin = (parties.path or "/") + (f"?{parties.query}" if parties.query else "")
        # Le motif le plus long l'emporte ; à égalité, Allow l'emporte.
        applicables = [
            (len(motif), autorise)
            for autorise, motif in self._groupe.regles
            if _correspond(motif, chemin)
        ]
        return max(applicables)[1] if applicables else True
