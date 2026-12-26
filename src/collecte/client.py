"""Client HTTP poli : cadence lente et robots.txt vérifié avant chaque requête.

Cadence tenue domaine par domaine : au moins DELAI_MIN secondes entre deux requêtes vers un
même domaine ; un Crawl-delay plus long déclaré par son robots.txt s'applique à ce domaine.
Plusieurs clients (un par site, sites collectés en parallèle) peuvent partager une même
`Cadence` : la règle vaut alors pour toutes leurs requêtes réunies.

Recul sur 429 (ou 503 avec Retry-After) : attente de ce que le serveur indique (secondes ou date
HTTP), sinon 30, 60 puis 120 s ; trois relances au plus sur la même URL ; à chaque déclenchement
le délai du domaine double (1, 2, 4, 8 s, plafond 8 s) jusqu'à la fin de l'exécution, sans jamais
passer sous le Crawl-delay. Un Retry-After de plus de 600 s n'est pas attendu. Les valeurs
30/60/120, le doublement et les plafonds sont des choix de conception, pas des mesures. Un 429
qui subsiste est rendu à l'appelant, qui arrête le site.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

import requests

from .robots import Robots

AGENT = "seo-geo-audit"
USER_AGENT = f"{AGENT}/0.1 (+https://github.com/Mhadine3/seo-geo-audit)"
DELAI_MIN = 1.0  # secondes entre deux requêtes vers un même domaine, jamais moins
DELAI_DEFAUT = DELAI_MIN
TIMEOUT = 20
TAILLE_MAX = 50 * 1024 * 1024  # limite du protocole sitemap
REDIRECTIONS_MAX = 5
TYPES_HTML = ("text/html", "application/xhtml+xml")
ESSAIS_RESEAU = 2  # une coupure passagère ne doit pas faire perdre un site
ATTENTES_429 = (30, 60, 120)  # secondes, sans Retry-After : une par relance (choix de conception)
RETRY_AFTER_MAX = 600  # au-delà, on n'attend pas : le site est arrêté
RECUL_MAX = 8.0  # plafond du délai d'un domaine après des 429, secondes


ECHEC_LOCAL = "connexion refusée par le proxy local, le site n'a pas été contacté"


class CollecteErreur(Exception):
    """Ressource non récupérable (réseau, statut, taille, robots.txt)."""


@dataclass(frozen=True)
class Reponse:
    """Réponse à un GET ; `corps` n'est rempli que pour une page HTML en 200."""

    statut: int
    type_contenu: str = ""
    encodage: str | None = None  # charset déclaré dans l'en-tête, sinon None
    redirection: str = ""
    corps: bytes = b""


def _lire_corps(reponse: requests.Response, url: str) -> bytes:
    corps = bytearray()
    try:
        for bloc in reponse.iter_content(65536):
            corps += bloc
            if len(corps) > TAILLE_MAX:
                raise CollecteErreur(f"{url} : réponse trop volumineuse")
    except requests.RequestException as erreur:
        raise CollecteErreur(f"{url} : {type(erreur).__name__}") from erreur
    return bytes(corps)


def domaine(url: str) -> str:
    """Hôte sans `www.` : www.exemple.fr et exemple.fr partagent la même cadence."""
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _attente_demandee(valeur: str) -> float | None:
    """Secondes demandées par un Retry-After (nombre ou date HTTP), None s'il est absent ou illisible."""
    valeur = valeur.strip()
    if valeur.isdecimal():
        return float(valeur)
    try:
        date = parsedate_to_datetime(valeur)
    except (TypeError, ValueError, IndexError):
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())


class Cadence:
    """Instant de la dernière requête par domaine, sûr entre fils d'exécution.

    Les requêtes vers un même domaine passent une à une (verrou du domaine) ; chacune attend
    le délai depuis la fin de la précédente, quel que soit le client qui l'a envoyée.
    """

    def __init__(self) -> None:
        self._verrou = threading.Lock()
        self._verrous: dict[str, threading.Lock] = {}
        self._derniere: dict[str, float] = {}
        self._recul: dict[str, float] = {}  # domaine -> délai porté par les 429 déjà reçus
        self._429: dict[str, int] = {}  # domaine -> réponses HTTP 429 reçues

    def noter_429(self, cle: str) -> None:
        """Compte une réponse 429. Sous `verrou(cle)`."""
        self._429[cle] = self._429.get(cle, 0) + 1

    def reponses_429(self, cle: str) -> int:
        return self._429.get(cle, 0)

    def recul(self, cle: str) -> float:
        return self._recul.get(cle, 0.0)

    def doubler(self, cle: str, courant: float) -> None:
        """Après un 429 : le délai du domaine double, plafonné à RECUL_MAX. Sous `verrou(cle)`."""
        self._recul[cle] = min(RECUL_MAX, max(self._recul.get(cle, 0.0), courant) * 2)

    def verrou(self, cle: str) -> threading.Lock:
        with self._verrou:
            return self._verrous.setdefault(cle, threading.Lock())

    def attendre(self, cle: str, delai: float) -> None:
        """À appeler sous `verrou(cle)`."""
        if cle in self._derniere:
            time.sleep(max(0.0, self._derniere[cle] + delai - time.monotonic()))

    def noter(self, cle: str) -> None:
        self._derniere[cle] = time.monotonic()


class ClientPoli:
    def __init__(self, delai: float = DELAI_DEFAUT, cadence: Cadence | None = None):
        self.delai = max(delai, DELAI_MIN)  # délai demandé, jamais sous le minimum
        self._cadence = cadence or Cadence()
        self._crawl_delay: dict[str, float] = {}  # domaine -> Crawl-delay de son robots.txt
        self._robots: dict[str, Robots] = {}
        self._session = requests.Session()
        self._session.headers["User-Agent"] = USER_AGENT

    def delai_pour(self, url: str) -> float:
        """Délai du domaine de `url` : le plus long du délai demandé, du Crawl-delay et du recul
        porté par les 429 reçus. Jamais sous le Crawl-delay, même au-delà de RECUL_MAX."""
        cle = domaine(url)
        return max(self.delai, self._crawl_delay.get(cle, 0.0), self._cadence.recul(cle))

    def _requete(self, methode: str, url: str) -> requests.Response:
        """Une requête, sans suivre les redirections, en respectant la cadence du domaine."""
        cle = domaine(url)
        with self._cadence.verrou(cle):
            return self._requete_cadencee(methode, url, cle)

    def _requete_cadencee(self, methode: str, url: str, cle: str) -> requests.Response:
        coupures = relances = 0
        while True:
            self._cadence.attendre(cle, self.delai_pour(url))
            try:
                reponse = self._session.request(
                    methode, url, timeout=TIMEOUT, allow_redirects=False, stream=True
                )
            except requests.exceptions.ProxyError as erreur:
                # Refus du proxy de la machine qui collecte : le site n'y est pour rien.
                raise CollecteErreur(f"{url} : {ECHEC_LOCAL}") from erreur
            except (requests.ConnectionError, requests.Timeout) as erreur:
                coupures += 1
                if coupures < ESSAIS_RESEAU:
                    continue
                raise CollecteErreur(f"{url} : site injoignable ({type(erreur).__name__})") from erreur
            except (requests.RequestException, ValueError) as erreur:
                raise CollecteErreur(f"{url} : {type(erreur).__name__}") from erreur
            finally:
                self._cadence.noter(cle)
            demande = reponse.headers.get("Retry-After", "")
            if reponse.status_code != 429 and not (reponse.status_code == 503 and demande):
                return reponse
            # Le serveur demande de ralentir : le délai du domaine double, puis on attend.
            if reponse.status_code == 429:
                self._cadence.noter_429(cle)
            self._cadence.doubler(cle, self.delai_pour(url))
            attente = _attente_demandee(demande)
            if attente is None:
                attente = ATTENTES_429[min(relances, len(ATTENTES_429) - 1)]
            if relances >= len(ATTENTES_429) or attente > RETRY_AFTER_MAX:
                return reponse  # 429 persistant, ou demande jugée excessive : l'appelant arrête
            reponse.close()
            time.sleep(attente)
            relances += 1

    def _get(self, url: str, verifier_robots: bool) -> tuple[int, str, bytes]:
        """GET en suivant les redirections ; robots.txt est revérifié à chaque étape."""
        for _ in range(REDIRECTIONS_MAX + 1):
            if verifier_robots:
                self._exiger_autorisation(url)
            with self._requete("GET", url) as reponse:
                if reponse.is_redirect:
                    url = urljoin(url, reponse.headers["Location"])
                    continue
                corps = _lire_corps(reponse, url) if reponse.status_code == 200 else b""
                return reponse.status_code, url, corps
        raise CollecteErreur(f"{url} : trop de redirections")

    def robots(self, url: str) -> Robots:
        """robots.txt de l'origine de `url` (lu une seule fois par origine)."""
        parties = urlsplit(url)
        origine = f"{parties.scheme}://{parties.netloc}"
        if origine not in self._robots:
            try:
                statut, _, corps = self._get(f"{origine}/robots.txt", verifier_robots=False)
                cause = f"HTTP {statut}"
            except CollecteErreur as erreur:
                statut, corps, cause = 0, b"", str(erreur).rpartition(" : ")[2]
            if statut == 200:
                robots = Robots(corps.decode("utf-8", errors="replace"), AGENT)
            elif 400 <= statut < 500 and statut != 429:
                robots = Robots("", AGENT)  # pas de robots.txt : aucune restriction
            else:
                robots = Robots.interdit_tout(cause)
            self._robots[origine] = robots
            if robots.crawl_delay:
                cle = domaine(url)
                self._crawl_delay[cle] = max(self._crawl_delay.get(cle, 0.0), robots.crawl_delay)
        return self._robots[origine]

    def _exiger_autorisation(self, url: str) -> None:
        robots = self.robots(url)
        if not robots.autorise(url):
            raise CollecteErreur(f"{url} : {robots.motif_refus}")

    def telecharger(self, url: str) -> tuple[str, bytes]:
        """Renvoie (URL finale, corps) ou lève CollecteErreur."""
        statut, finale, corps = self._get(url, verifier_robots=True)
        if statut != 200:
            raise CollecteErreur(f"{url} : HTTP {statut}")
        return finale, corps

    def page(self, url: str) -> Reponse:
        """GET d'une page, sans suivre les redirections (l'appelant décide de la suite)."""
        self._exiger_autorisation(url)
        with self._requete("GET", url) as reponse:
            type_contenu, _, parametres = reponse.headers.get("Content-Type", "").partition(";")
            charset = re.search(r"charset=[\"']?([\w.:-]+)", parametres, re.IGNORECASE)
            type_contenu = type_contenu.strip().lower()
            lisible = reponse.status_code == 200 and type_contenu in TYPES_HTML
            return Reponse(
                statut=reponse.status_code,
                type_contenu=type_contenu,
                encodage=charset.group(1) if charset else None,
                redirection=urljoin(url, reponse.headers["Location"]) if reponse.is_redirect else "",
                corps=_lire_corps(reponse, url) if lisible else b"",
            )

    def statut(self, url: str) -> int:
        """Statut HTTP de l'URL elle-même (une redirection reste 301/302), sans lire le corps."""
        self._exiger_autorisation(url)
        with self._requete("HEAD", url) as reponse:
            code = reponse.status_code
        if code in (405, 501):  # HEAD non pris en charge
            with self._requete("GET", url) as reponse:
                code = reponse.status_code
        return code
