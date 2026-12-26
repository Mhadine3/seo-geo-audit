"""Conservation du HTML reçu : tout nouveau signal pourra être extrait sans recollecte.

- Un fichier par page : `<dossier>/<sha256(url)[:16]>.html.gz`, écrit au moment de la visite.
- Un index `html_<site>.csv` (une ligne par URL de l'échantillon, dans l'ordre de l'inventaire) :
  url, url_finale, statut_http, erreur, fichier, encodage, collecte_le (UTC, ISO 8601).
  `fichier` est vide quand rien n'est archivé (404, redirection, page non HTML, vérification
  anti-robot, page non visitée) : l'index suffit alors à refaire la ligne de `contenu_<site>.csv`.
- `src/collecte/rejouer.py` refait le contenu depuis l'archive, sans aucune requête.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
from datetime import datetime, timezone
from pathlib import Path

COLONNES_INDEX = ["url", "url_finale", "statut_http", "erreur", "fichier", "encodage", "collecte_le"]


def maintenant() -> str:
    """Instant UTC, ISO 8601, à la seconde."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def nom_de_fichier(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16] + ".html.gz"


class Archive:
    """`dossier` : les pages ; `index` : le CSV des URLs de l'échantillon."""

    def __init__(self, dossier: Path, index: Path):
        self.dossier = Path(dossier)
        self.index = Path(index)
        self._gardees: dict[str, tuple[str, str]] = {}  # url -> (fichier, encodage)
        self._instants: dict[str, str] = {}  # url -> instant de la requête

    def garder(self, url: str, corps: bytes, encodage: str | None, instant: str) -> str:
        """Écrit la page tout de suite et renvoie son nom de fichier."""
        fichier = nom_de_fichier(url)
        self.dossier.mkdir(parents=True, exist_ok=True)
        tampon = io.BytesIO()
        with gzip.GzipFile(fileobj=tampon, mode="wb", mtime=0) as flux:  # mtime=0 : octets stables
            flux.write(corps)
        (self.dossier / fichier).write_bytes(tampon.getvalue())
        self._gardees[url] = (fichier, encodage or "")
        self._instants[url] = instant
        return fichier

    def noter_instant(self, url: str, instant: str) -> None:
        """Instant d'une requête dont la page n'est pas archivée (erreur, redirection…)."""
        self._instants.setdefault(url, instant)

    def instant(self, url: str) -> str:
        return self._instants.get(url, "")

    def ecrire_index(self, lignes: list[dict]) -> None:
        """Une ligne par URL de `lignes` (celles de `contenu_<site>.csv`, ordre de l'inventaire)."""
        self.index.parent.mkdir(parents=True, exist_ok=True)
        with self.index.open("w", newline="", encoding="utf-8") as fichier:
            ecrivain = csv.DictWriter(fichier, COLONNES_INDEX)
            ecrivain.writeheader()
            for ligne in lignes:
                url = str(ligne["url"])
                archivee, encodage = self._gardees.get(url, ("", ""))
                ecrivain.writerow({
                    "url": url, "url_finale": ligne.get("url_finale", ""),
                    "statut_http": ligne.get("statut_http", ""), "erreur": ligne.get("erreur", ""),
                    "fichier": archivee, "encodage": encodage, "collecte_le": ligne.get("collecte_le", ""),
                })


def lire_page(dossier: Path, fichier: str) -> bytes:
    with gzip.open(Path(dossier) / fichier, "rb") as flux:
        return flux.read()
