"""Découverte des URLs d'un site : les sitemaps, puis les liens de la page de départ que les
sitemaps ne listent pas (tous les liens à défaut de sitemap).

La page de départ, lue ici, est gardée (`Decouverte.depart_html`) : le passage unique en extrait
le contenu sans la redemander.
"""

from __future__ import annotations

import gzip
import io
import re
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from .archive import maintenant
from .client import TAILLE_MAX, ClientPoli, CollecteErreur

SITEMAPS_USUELS = ("/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml")
# Origine d'une URL qui ne vient d'aucun sitemap (colonne `sitemap_origine` de l'inventaire).
ORIGINE_DEPART = "page de départ"
ORIGINE_LIENS = "liens de la page de départ"

_LOCALE = re.compile(r"[a-z]{2}([-_][a-z]{2})?", re.IGNORECASE)
_RESSOURCE = re.compile(
    r"\.(jpe?g|png|gif|webp|avif|svg|ico|css|js|json|xml|pdf|zip|gz|mp[34]|webm|woff2?)$",
    re.IGNORECASE,
)


@dataclass
class Decouverte:
    urls: list[str] = field(default_factory=list)
    interdites: int = 0  # URLs trouvées mais exclues par robots.txt
    sitemaps_lus: int = 0
    sitemaps_demandes: int = 0  # sitemaps demandés au serveur, lus ou non (une requête chacun)
    # Sitemaps déclarés (robots.txt, ou listés par un index) qui n'ont pas pu être lus, et
    # lecture coupée par `max_sitemaps` : l'inventaire est alors incomplet. Un 404 sur une
    # adresse usuelle non déclarée n'en fait pas partie.
    sitemaps_non_lus: list[str] = field(default_factory=list)
    avertissements: list[str] = field(default_factory=list)
    source: str = ""  # « sitemap » ou « liens de la page de départ »
    depart: str = ""  # URL de départ après redirection
    depart_html: bytes | None = None  # corps de la page de départ, déjà téléchargé
    depart_le: str = ""  # instant (UTC, ISO 8601) où la page de départ a été reçue
    # URL -> adresse du premier sitemap qui la liste, sinon ORIGINE_DEPART ou ORIGINE_LIENS.
    origines: dict[str, str] = field(default_factory=dict)
    # URL -> préfixe de langue ou de pays qui la fait exclure (rempli par `passage_unique`).
    exclues_langue: dict[str, str] = field(default_factory=dict)

    @property
    def retenues(self) -> list[str]:
        """Les URLs de la langue demandée, dans l'ordre de la découverte."""
        return [u for u in self.urls if u not in self.exclues_langue]


def normaliser(url: str) -> str | None:
    """URL absolue http(s) sans fragment, ou None si inexploitable."""
    try:
        parties = urlsplit(url.strip())
        if parties.scheme.lower() not in ("http", "https") or not parties.hostname:
            return None
        return urlunsplit(
            (parties.scheme.lower(), parties.netloc.lower(), parties.path or "/", parties.query, "")
        )
    except ValueError:
        return None


def _hote(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _cle(url: str) -> tuple[str, str, str]:
    """Clé de comparaison : hôte sans `www.`, chemin sans barre finale, paramètres. http et
    https ne se distinguent pas."""
    parties = urlsplit(normaliser(url) or url)
    return _hote(url), parties.path.rstrip("/"), parties.query


def _deja_listee(lien: str, listees: set[tuple[str, str, str]]) -> bool:
    """Le lien est déjà au sitemap, sous une autre écriture ou avec des paramètres en plus.
    Un lien avec paramètres dont l'adresse nue n'y est pas reste à suivre."""
    if normaliser(lien) is None:
        return False
    hote, chemin, requete = _cle(lien)
    return (hote, chemin, requete) in listees or bool(requete and (hote, chemin, "") in listees)


def meme_site(url_a: str, url_b: str) -> bool:
    """Même hôte, à `www.` près."""
    return _hote(url_a) == _hote(url_b)


def lire_sitemap(contenu: bytes) -> tuple[list[str], list[str]]:
    """Renvoie (URLs de pages, URLs de sous-sitemaps). Accepte le gzip."""
    if contenu.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(contenu)) as flux:
            contenu = flux.read(TAILLE_MAX + 1)
        if len(contenu) > TAILLE_MAX:
            raise ValueError("sitemap décompressé trop volumineux")
    racine = ElementTree.fromstring(contenu.strip())
    pages: list[str] = []
    enfants: list[str] = []
    for entree in racine:
        type_entree = entree.tag.rpartition("}")[2]
        cible = {"url": pages, "sitemap": enfants}.get(type_entree)
        if cible is None:
            continue
        # Enfants directs seulement : <image:loc> est imbriqué dans <image:image>.
        for noeud in entree:
            if noeud.tag.rpartition("}")[2] == "loc" and noeud.text:
                cible.append(noeud.text.strip())
    return pages, enfants


def lire_liens(html: bytes, base: str) -> list[str]:
    """Cibles des liens <a href> uniquement ; le texte de la page n'est pas conservé."""
    liens = []
    for balise in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        try:
            lien = urljoin(base, balise["href"].strip())
            if not _RESSOURCE.search(urlsplit(lien).path):
                liens.append(lien)
        except ValueError:
            continue
    return liens


def decouvrir(
    url_depart: str, client: ClientPoli, max_sitemaps: int | None = None
) -> Decouverte:
    """Liste les URLs publiques du site autorisées par robots.txt.

    `max_sitemaps` borne la lecture des très gros sites ; une coupure est signalée.
    """
    resultat = Decouverte()
    depart = normaliser(url_depart)
    if depart is None:
        raise ValueError(f"URL invalide : {url_depart}")

    liens: list[str] = []
    try:
        finale, html = client.telecharger(depart)
        depart = normaliser(finale) or depart
        resultat.depart_html = html
        resultat.depart_le = maintenant()
        liens = lire_liens(html, finale)
    except CollecteErreur as erreur:
        resultat.avertissements.append(f"page de départ non lue — {erreur}")
    resultat.depart = depart
    du_sitemap: list[str] = []
    origine_de: dict[str, str] = {}  # URL normalisée -> premier sitemap qui la liste

    declares = client.robots(depart).sitemaps
    a_lire = [urljoin(depart, s) for s in declares] or [urljoin(depart, SITEMAPS_USUELS[0])]
    # Rien de déclaré : les autres adresses usuelles ne sont essayées qu'après un 404.
    secours = [] if declares else [urljoin(depart, s) for s in SITEMAPS_USUELS[1:]]
    attendus = {urljoin(depart, s) for s in declares}  # déclarés ou listés par un index
    deja_lus: set[str] = set()
    while a_lire:
        adresse = a_lire.pop(0)
        if adresse in deja_lus:
            continue
        if max_sitemaps is not None and len(deja_lus) >= max_sitemaps:
            message = f"lecture arrêtée après {max_sitemaps} sitemaps : liste d'URLs partielle"
            resultat.avertissements.append(message)
            resultat.sitemaps_non_lus.append(message)
            break
        deja_lus.add(adresse)
        resultat.sitemaps_demandes += 1
        try:
            pages, enfants = lire_sitemap(client.telecharger(adresse)[1])
        except CollecteErreur as erreur:
            resultat.avertissements.append(f"sitemap non lu — {erreur}")
            if not (str(erreur).endswith("HTTP 404") and adresse not in attendus):
                resultat.sitemaps_non_lus.append(f"sitemap non lu — {erreur}")
            if secours and str(erreur).endswith("HTTP 404"):
                a_lire.append(secours.pop(0))
            continue
        except (ElementTree.ParseError, OSError, EOFError, zlib.error, ValueError):
            resultat.avertissements.append(f"sitemap illisible — {adresse}")
            resultat.sitemaps_non_lus.append(f"sitemap illisible — {adresse}")
            continue
        resultat.sitemaps_lus += 1
        du_sitemap += pages
        for page in pages:
            origine_de.setdefault(normaliser(page) or page, adresse)
        attendus.update(enfants)
        a_lire += enfants

    # Sitemap présent : ses pages, puis les liens de la page de départ que le sitemap ne liste pas.
    if any(normaliser(u) and meme_site(normaliser(u), depart) for u in du_sitemap):
        listees = {_cle(u) for u in [depart, *du_sitemap] if normaliser(u)}
        absents = [l for l in liens if not _deja_listee(l, listees)]
        candidates, resultat.source = [depart, *du_sitemap, *absents], "sitemap"
    else:
        candidates, resultat.source = [depart, *liens], "liens de la page de départ"
    vues: set[str] = set()
    for candidate in candidates:
        url = normaliser(candidate)
        if url is None or url in vues or not meme_site(url, depart):
            continue
        vues.add(url)
        if client.robots(url).autorise(url):
            resultat.urls.append(url)
            resultat.origines[url] = (
                origine_de.get(url) if resultat.source == "sitemap" else None
            ) or (ORIGINE_DEPART if url == depart else ORIGINE_LIENS)
        else:
            resultat.interdites += 1
    return resultat


def sections(urls: Iterable[str]) -> dict[str, str]:
    """Associe chaque URL à sa section, c'est-à-dire son premier dossier.

    `/blog/a` et `/blog` -> `/blog/` ; `/contact` (sans sous-page) -> `/`.
    Un préfixe de langue est conservé : `/fr/blog/a` -> `/fr/blog/`.
    """
    decoupes: dict[str, tuple[str, list[str]]] = {}
    for url in urls:
        segments = [s for s in urlsplit(url).path.split("/") if s]
        prefixe = "/"
        if segments and _LOCALE.fullmatch(segments[0]):
            prefixe = f"/{segments.pop(0)}/"
        decoupes[url] = (prefixe, segments)
    dossiers = {(p, s[0]) for p, s in decoupes.values() if len(s) > 1}
    return {
        url: f"{p}{s[0]}/" if s and (p, s[0]) in dossiers else p
        for url, (p, s) in decoupes.items()
    }
