"""Reconnaître la plateforme d'un site et lire le gabarit d'une page, depuis le HTML archivé.

Aucune requête réseau : la lecture part de `html_<site>.csv` et du dossier `html/` (voir
`src/collecte/archive.py`).

Reconnaissance : l'accueil et 5 pages archivées réparties. Une plateforme est retenue si une de ses
signatures propres (fichier ou balise generator) figure sur au moins la moitié des pages lues et si
aucune autre n'atteint ce niveau ; WooCommerce l'emporte sur WordPress, qu'il inclut. Sinon
« inconnue » : jamais devinée. Des mots isolés (`/modules/`, `/themes/`) ne sont pas des signatures.
"""

from __future__ import annotations

import csv
import gzip
import re
from pathlib import Path
from urllib.parse import urlsplit

from .profils import FAIBLE, FORT, INCONNUE, Profil, profils

PAGES_REPARTIES = 5
_BODY = re.compile(r"<body\b[^>]*?\bclass\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.IGNORECASE | re.DOTALL)
_GENERATOR = re.compile(
    r"<meta\b[^>]*?\bname\s*=\s*[\"']generator[\"'][^>]*?\bcontent\s*=\s*[\"']([^\"']*)[\"']"
    r"|<meta\b[^>]*?\bcontent\s*=\s*[\"']([^\"']*)[\"'][^>]*?\bname\s*=\s*[\"']generator[\"']",
    re.IGNORECASE | re.DOTALL,
)
csv.field_size_limit(2**31 - 1)


class ArchiveSite:
    """Le HTML archivé d'un site : `dossier/html_<site>.csv` et `dossier/html/`."""

    def __init__(self, dossier: Path, site: str):
        self.dossier = Path(dossier)
        self.index = self.dossier / f"html_{site}.csv"
        self.fichiers: dict[str, str] = {}  # url -> nom du fichier archivé, dans l'ordre de l'index
        try:
            with self.index.open(encoding="utf-8", newline="") as f:
                for ligne in csv.DictReader(f):
                    if ligne.get("fichier"):
                        self.fichiers[ligne["url"]] = ligne["fichier"]
        except OSError:
            pass

    def __bool__(self) -> bool:
        return bool(self.fichiers)

    def html(self, url: str) -> str | None:
        nom = self.fichiers.get(url)
        if not nom:
            return None
        try:
            with gzip.open(self.dossier / "html" / nom, "rb") as f:
                return f.read().decode("utf-8", errors="replace")
        except OSError:
            return None

    def echantillon(self) -> list[str]:
        """L'accueil, puis 5 pages réparties (le centre de 5 tranches égales des autres pages)."""
        urls = list(self.fichiers)
        if not urls:
            return []
        accueil = next((u for u in urls if urlsplit(u).path in ("", "/")), urls[0])
        autres = [u for u in urls if u != accueil]
        m = len(autres)
        choisies = [autres[(2 * i + 1) * m // (2 * PAGES_REPARTIES)] for i in range(PAGES_REPARTIES)] if m else []
        return [accueil, *dict.fromkeys(choisies)]


def classes_body(html: str) -> tuple[str, ...]:
    """Les classes de la balise <body>, en minuscules, dans l'ordre de la page."""
    m = _BODY.search(html)
    if not m:
        return ()
    return tuple((m.group(1) or m.group(2) or "").lower().split())


def generators(html: str) -> tuple[str, ...]:
    return tuple((m.group(1) or m.group(2) or "").lower() for m in _GENERATOR.finditer(html))


def a_une_signature(profil: Profil, html: str) -> bool:
    bas = html.lower()
    if any(f in bas for f in profil.fichiers):
        return True
    return any(g in valeur for g in profil.generators for valeur in generators(html))


def reconnaitre(pages: list[str]) -> str:
    """Nom de la plateforme d'après le HTML des pages lues, ou « inconnue »."""
    n = len(pages)
    if n == 0:
        return INCONNUE
    retenues = {
        p.nom for p in profils().values() if 2 * sum(a_une_signature(p, h) for h in pages) >= n
    }
    if {"woocommerce", "wordpress"} <= retenues:
        retenues.discard("wordpress")
    return next(iter(retenues)) if len(retenues) == 1 else INCONNUE


def plateforme_du_site(archive: ArchiveSite) -> str:
    pages = [h for h in (archive.html(u) for u in archive.echantillon()) if h is not None]
    return reconnaitre(pages)


def gabarit(nom_plateforme: str, url: str, html: str | None) -> tuple[str, str, str]:
    """(gabarit lu, famille qu'il donne, force) ; ("", "", "") si la plateforme est inconnue ou si rien ne s'applique.

    Un gabarit **fort** dit ce que la page contient (produit, catégorie, article, blog…) ; un gabarit
    **faible** dit seulement « page écrite à la main » (`page`, `home`…). Si la page porte les deux, le fort
    est rendu. Classe de <body> : la première classe de la force présente sur la page. Oxatis, sans classe :
    le suffixe de l'adresse (`-c2x`…), fort ; il est lu même sans HTML archivé."""
    profil = profils().get(nom_plateforme)
    if profil is None:
        return "", "", ""
    if profil.suffixes:
        segment = [s for s in urlsplit(url).path.split("/") if s]
        if segment:
            for motif, famille, force in profil.suffixes:
                trouve = motif.search(segment[-1])
                if trouve:
                    return trouve.group(0).rsplit("x", 1)[0] + "x", famille, force
    if html and profil.classes_body:
        presentes = set(classes_body(html))
        for force_voulue in (FORT, FAIBLE):
            for classe, famille, force in profil.classes_body:
                if force == force_voulue and classe in presentes:
                    return classe, famille, force
    return "", "", ""
