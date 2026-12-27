"""python -m src.comparaison --dossier data/concurrents/argasol.fr --client www.argasol.fr

Écrit dans le dossier : comparaison.csv, familles.csv, comparaison.md. Aucune requête réseau.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from .comparer import EXEMPLES, GROUPES, PORTEES, Page, Resultat, Site, colonnes_sites, comparer
from .statuts import ABSENT, COUVERT, FAIBLE, MANQUES, NON_RETENU, POINT_FORT, SANS_PAGE
from .termes import charger_marques

csv.field_size_limit(2**31 - 1)
MARQUES = Path("data/marques_argasol.fr.csv")
COLONNES_TETE = ["id", "terme", "type", "statut", "concurrents_couvrants", "concurrents_total",
                 "mediane_part_dediees", *(f"exemple_{k + 1}" for k in range(EXEMPLES))]
ORDRE_STATUTS = (ABSENT, SANS_PAGE, FAIBLE, COUVERT, POINT_FORT)
FAMILLES = ("produit", "catégorie", "éditorial", "information", "indéterminée")


def part(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.1f} %)".replace(".", ",") if d else f"{n}/0"


def _lire(chemin: Path) -> list[dict[str, str]]:
    with chemin.open(encoding="utf-8-sig", newline="") as fichier:
        return list(csv.DictReader(fichier))


def charger_site(dossier: Path, ligne: dict[str, str]) -> Site:
    site = ligne["site"]
    nom = site.replace(":", "_")
    contenu = dossier / nom / f"contenu_{nom}.csv"
    if ligne["statut"] != "collecté":
        return Site(site, [], False, f"statut {ligne['statut']}")
    if not contenu.exists():
        return Site(site, [], False, "contenu absent")
    pages = []
    for l in _lire(contenu):
        if l["mots"] == "":
            continue
        if "famille" not in l:
            raise ValueError(f"{contenu} : colonne famille absente (lancer `python -m src.modeles familles`)")
        pages.append(Page(l["url"], l["titre"], l["h1"], l["texte"], l["famille"]))
    return Site(site, pages)


def charger(dossier: Path, client: str) -> tuple[Site, list[Site]]:
    bilan = _lire(dossier / "bilan.csv")
    sites = {l["site"]: l for l in bilan if not l["statut"].startswith("écarté")}
    if client not in sites:
        raise ValueError(f"client {client!r} absent de {dossier / 'bilan.csv'} (sites : {', '.join(sorted(sites))})")
    concurrents = [charger_site(dossier, l) for l in bilan if l["site"] in sites and l["site"] != client]
    return charger_site(dossier, sites[client]), concurrents


def ecrire(resultat: Resultat, dossier: Path) -> None:
    client, concurrents = resultat.sites[0], resultat.sites[1:]
    calcules = [client, *(c for c in concurrents if c.mesure)]
    colonnes = [*COLONNES_TETE, *colonnes_sites([s.nom for s in calcules])]
    with (dossier / "comparaison.csv").open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.DictWriter(fichier, colonnes, lineterminator="\n")
        ecrivain.writeheader()
        ecrivain.writerows(resultat.lignes)
    with (dossier / "familles.csv").open("w", newline="", encoding="utf-8") as fichier:
        ecrivain = csv.writer(fichier, lineterminator="\n")
        ecrivain.writerow(["site", "role", "mesure", "pages_analysees", *FAMILLES, "contenu"])
        for site in resultat.sites:
            nb = {f: sum(p.famille == f for p in site.pages) for f in FAMILLES}
            ecrivain.writerow([site.nom, "client" if site is client else "concurrent",
                               "oui" if site.mesure else f"non ({site.note})", len(site.pages),
                               *(nb[f] for f in FAMILLES), nb["éditorial"] + nb["information"]])
    (dossier / "comparaison.md").write_text(markdown(resultat), encoding="utf-8", newline="\n")


def markdown(resultat: Resultat) -> str:
    client, concurrents = resultat.sites[0], resultat.sites[1:]
    mesures = [c for c in concurrents if c.mesure]
    lignes = [
        "# Comparaison des mots-clés", "",
        f"- Client : {client.nom} ({len(client.pages)} pages analysées)",
        f"- Concurrents mesurés : {len(mesures)} — " + ", ".join(f"{c.nom} ({len(c.pages)})" for c in mesures),
    ]
    for c in concurrents:
        if not c.mesure:
            lignes.append(f"- **Exclu du dénominateur** : {c.nom} ({c.note})")
    lignes += ["", f"Mots-clés étudiés (présents dans un titre ou un H1) : {resultat.termes_etudies}", "",
               "## Effectif par statut", "", "| statut | mots-clés |", "|---|---|"]
    lignes += [f"| {s} | {resultat.effectifs[s]} |" for s in (*ORDRE_STATUTS, NON_RETENU)]
    manques = [l for l in resultat.lignes if l["statut"] in MANQUES]
    lignes += ["", f"## 30 premiers manques (sur {len(manques)})", "",
               "| id | terme | statut | concurrents | exemple |", "|---|---|---|---|---|"]
    for l in manques[:30]:
        lignes.append(f"| {l['id']} | {l['terme']} | {l['statut']} | "
                      f"{l['concurrents_couvrants']}/{l['concurrents_total']} | {l['exemple_1']} |")
    forts = [l for l in resultat.lignes if l["statut"] == POINT_FORT]
    lignes += ["", f"## 15 premiers points forts (sur {len(forts)})", "",
               "| id | terme | pages dédiées du client | concurrents |", "|---|---|---|---|"]
    for l in forts[:15]:
        lignes.append(f"| {l['id']} | {l['terme']} | {part(l[f'dediees:{client.nom}'], l[f'pages:{client.nom}'])} "
                      f"| {l['concurrents_couvrants']}/{l['concurrents_total']} |")
    return "\n".join(lignes) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.comparaison",
                                     description="Mots-clés : client contre concurrents.")
    parser.add_argument("--dossier", type=Path, required=True, help="dossier des concurrents (bilan.csv)")
    parser.add_argument("--client", required=True, help="clé du client dans bilan.csv (www.argasol.fr)")
    parser.add_argument("--marques", type=Path, default=MARQUES, help="défaut : %(default)s")
    args = parser.parse_args(argv)
    try:
        marques = charger_marques(args.marques)
        client, concurrents = charger(args.dossier, args.client)
    except (OSError, ValueError, KeyError) as erreur:
        parser.error(str(erreur))
    if not client.mesure:
        parser.error(f"client non mesurable : {client.note}")
    resultat = comparer(client, concurrents, marques)
    ecrire(resultat, args.dossier)
    print(markdown(resultat).split("\n## 30")[0])
    print(f"Écrit dans {args.dossier} : comparaison.csv, familles.csv, comparaison.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
