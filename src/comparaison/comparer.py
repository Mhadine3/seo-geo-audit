"""Comparaison des mots-clés du client avec ceux des concurrents (architecture 006)."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction

from .statuts import MANQUES, NON_RETENU, POINT_FORT, statut
from .termes import Extracteur, est_marque, nettoyer_titres

GROUPES = {"produit": "produit", "catégorie": "catégorie", "éditorial": "contenu", "information": "contenu"}
PORTEES = ("entier", "produit", "catégorie", "contenu")  # les pages indéterminées : « entier » seulement
EXEMPLES = 3


@dataclass(frozen=True)
class Page:
    url: str
    titre: str
    h1: str
    texte: str
    famille: str


@dataclass
class Site:
    nom: str
    pages: list[Page]
    mesure: bool = True  # False : site partiel ou bloqué, exclu du calcul et du dénominateur
    note: str = ""


@dataclass
class Resultat:
    lignes: list[dict] = field(default_factory=list)
    effectifs: Counter = field(default_factory=Counter)  # statut -> nombre de mots-clés
    termes_etudies: int = 0
    sites: list[Site] = field(default_factory=list)
    concurrents_mesures: int = 0


def _portees(page: Page) -> tuple[str, ...]:
    groupe = GROUPES.get(page.famille)
    return ("entier", groupe) if groupe else ("entier",)


def colonnes_sites(sites: list[str]) -> list[str]:
    """Colonnes par site : pages, pages dédiées et mentions, sur le site entier puis par groupe."""
    colonnes = []
    for nom in sites:
        for portee in PORTEES:
            suffixe = "" if portee == "entier" else f"_{portee}"
            colonnes += [f"dediees{suffixe}:{nom}", f"mentions{suffixe}:{nom}", f"pages{suffixe}:{nom}"]
    return colonnes


def comparer(client: Site, concurrents: list[Site], marques) -> Resultat:
    mesures = [c for c in concurrents if c.mesure]
    calcules = [client, *mesures]
    extracteur = Extracteur()
    pages_par = {s.nom: Counter(p for s_ in [s] for pg in s_.pages for p in _portees(pg)) for s in calcules}

    # Phase A : mots-clés du titre (nettoyé) et du H1 = pages dédiées ; ils fixent l'univers.
    dediees: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    urls: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    formes: dict[str, Counter] = defaultdict(Counter)
    cles_dediees: dict[tuple[str, int], set[str]] = {}
    for site in calcules:
        titres = nettoyer_titres([p.titre for p in site.pages])
        for i, (page, titre) in enumerate(zip(site.pages, titres)):
            trouves: dict[str, set[str]] = {}
            for texte in (titre, page.h1):
                for cle, vues in extracteur.termes(texte).items():
                    trouves.setdefault(cle, set()).update(vues)
            trouves = {c: f for c, f in trouves.items() if not est_marque(c, marques)}
            cles_dediees[(site.nom, i)] = set(trouves)
            for cle, vues in trouves.items():
                for portee in _portees(page):
                    dediees[cle][site.nom][portee] += 1
                urls[cle][site.nom].append(page.url)
                formes[cle].update(vues)
    univers = set(dediees)

    # Phase B : mentions = mots-clés du texte, du titre ou du H1 (même extraction).
    mentions: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for site in calcules:
        for i, page in enumerate(site.pages):
            dans_texte = {c: f for c, f in extracteur.termes(page.texte).items() if c in univers}
            for cle, vues in dans_texte.items():
                if cle not in cles_dediees[(site.nom, i)]:
                    formes[cle].update(vues)
            for cle in cles_dediees[(site.nom, i)] | set(dans_texte):
                for portee in _portees(page):
                    mentions[cle][site.nom][portee] += 1

    resultat = Resultat(termes_etudies=len(univers), sites=[client, *concurrents],
                        concurrents_mesures=len(mesures))
    brutes = []
    for cle in univers:
        d_client = dediees[cle][client.nom]["entier"]
        m_client = mentions[cle][client.nom]["entier"]
        etat, couvrants, med = statut(
            d_client, m_client, pages_par[client.nom]["entier"],
            [(dediees[cle][c.nom]["entier"], pages_par[c.nom]["entier"]) for c in mesures],
        )
        resultat.effectifs[etat] += 1
        if etat == NON_RETENU:
            continue
        forme = sorted(formes[cle].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        brutes.append((cle, forme, etat, couvrants, med, d_client))

    def rang(b):
        cle, forme, etat, couvrants, med, d_client = b
        if etat in MANQUES:
            return (0, -couvrants, -med, forme, cle)
        if etat == POINT_FORT:
            return (2, -d_client, 0, forme, cle)
        return (1, -couvrants, -med, forme, cle)

    brutes.sort(key=rang)
    for numero, (cle, forme, etat, couvrants, med, d_client) in enumerate(brutes, 1):
        couvrant = sorted(
            (c for c in mesures if dediees[cle][c.nom]["entier"] >= 1),
            key=lambda c: (-Fraction(dediees[cle][c.nom]["entier"], pages_par[c.nom]["entier"]), c.nom),
        )
        exemples = [sorted(urls[cle][c.nom])[0] for c in couvrant][:EXEMPLES]
        ligne = {
            "id": f"K{numero:04d}", "terme": forme, "type": "bigramme" if " " in cle else "mot",
            "statut": etat, "concurrents_couvrants": couvrants, "concurrents_total": len(mesures),
            "mediane_part_dediees": "" if med is None else f"{float(med):.6f}",
        }
        for k in range(EXEMPLES):
            ligne[f"exemple_{k + 1}"] = exemples[k] if k < len(exemples) else ""
        for site in calcules:
            for portee in PORTEES:
                suffixe = "" if portee == "entier" else f"_{portee}"
                ligne[f"dediees{suffixe}:{site.nom}"] = dediees[cle][site.nom][portee]
                ligne[f"mentions{suffixe}:{site.nom}"] = mentions[cle][site.nom][portee]
                ligne[f"pages{suffixe}:{site.nom}"] = pages_par[site.nom][portee]
        resultat.lignes.append(ligne)
    return resultat
