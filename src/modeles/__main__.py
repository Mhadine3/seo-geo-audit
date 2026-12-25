"""CLI du classifieur de type de page.

python -m src.modeles corpus                               télécharge et convertit le corpus
python -m src.modeles entrainer                            entraîne, évalue, enregistre
python -m src.modeles predire --contenu data/contenu_x.csv ajoute le type au CSV du site
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import joblib
import pandas as pd
import sklearn

from .classifieur import (
    NON_CLASSEE, Evaluation, classer, entrainer, evaluer, predire, separer, textes,
)
from .corpus import convertir, telecharger
from .regles import TYPES

CORPUS = Path("data/corpus_wcxb.csv")
MODELE = Path("data/modele_type_page.joblib")
RAPPORT = Path("data/evaluation_type_page.md")
COLONNES = ["type_de_page", "type_source", "type_confiance"]
_ANCIENNES = ["type_regle"]


def _lire(chemin: Path) -> pd.DataFrame:
    return pd.read_csv(chemin, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def _part(nombre: int, total: int) -> str:
    return f"{nombre}/{total} ({100 * nombre / total:.1f} %)" if total else "0/0"


def _matrice(evaluation: Evaluation) -> list[str]:
    confusion = evaluation.confusion
    sortie = [
        "| attendu ↓ / prédit → | " + " | ".join(confusion.columns) + " | retrouvées | précision |",
        "|---" * (len(confusion.columns) + 3) + "|",
    ]
    for type_page, ligne in confusion.iterrows():
        juste = int(ligne[type_page])
        cellules = [f"**{n}**" if c == type_page else str(n) for c, n in ligne.items()]
        sortie.append(
            f"| {type_page} | {' | '.join(cellules)} | {_part(juste, int(ligne.sum()))} "
            f"| {_part(juste, int(confusion[type_page].sum()))} |"
        )
    return sortie


def _rapport(corpus: pd.DataFrame) -> tuple[str, object]:
    entrainement, test, ecartees = separer(corpus)
    etiquetees = entrainement[~entrainement["regle"].isin(["", "accueil"])]
    recherche = entrainer(entrainement, "regle")
    modele = recherche.best_estimator_
    classement = classer(modele, test)
    predit = classement["type"]

    reel = evaluer(test["reference"], predit)
    hors_accueil = test[test["reference"] != "accueil"]
    sans_accueil = evaluer(hors_accueil["reference"], predit[hors_accueil.index])
    majoritaire = etiquetees["regle"].mode()[0]
    # Même base que le chiffre principal : hors accueil. La somme des pages par voie de
    # décision fait donc len(hors_accueil), pas len(test).
    par_source = {
        source: evaluer(hors_accueil.loc[lignes, "reference"], predit[lignes])
        for source, lignes in classement.loc[hors_accueil.index].groupby("source").groups.items()
    }
    temoin = entrainer(entrainement, "reference").best_estimator_
    plafond = evaluer(hors_accueil["reference"], predire(temoin, hors_accueil)["type"])

    effectifs = etiquetees["regle"].value_counts()
    lignes = [
        "# Évaluation du classifieur de type de page",
        "",
        "Corpus : WCXB (Murrough Foley, CC-BY-4.0), pages réelles, quasi toutes en anglais.",
        "Une règle décide si elle s'applique, sinon le modèle.",
        "",
        "## Données",
        "",
        f"- Entraînement du modèle : {len(etiquetees)} pages étiquetées par les règles, "
        f"{etiquetees['domaine'].nunique()} domaines",
        "- Par type : " + ", ".join(f"{t} {effectifs.get(t, 0)}" for t in TYPES if t != "accueil"),
        *(f"- Écartées de l'entraînement, {motif} : {n}" for motif, n in ecartees.items()),
        f"- Test : {len(test)} pages, {test['domaine'].nunique()} domaines ; domaines communs "
        f"avec l'entraînement : {len(set(test['domaine']) & set(etiquetees['domaine']))}",
        f"- Réglages retenus en validation croisée : {recherche.best_params_} "
        f"(F1 macro {recherche.best_score_:.3f})",
        "",
        "## Résultat, contre les types annotés par les auteurs du corpus",
        "",
        f"**Accuracy hors accueil : {_part(sans_accueil.justes, sans_accueil.total)}**",
        "",
        "C'est le chiffre à retenir. « Accueil » n'est pas annoté dans WCXB : la référence et la "
        "règle y sont toutes deux l'URL racine, donc justes par construction.",
        "",
        f"- Accueil compris : {_part(reel.justes, reel.total)}",
        f"- Repère, toujours répondre « {majoritaire} », hors accueil : "
        f"{_part(int((hors_accueil['reference'] == majoritaire).sum()), len(hors_accueil))}",
        "",
        *_matrice(reel),
        "",
        "## Détail",
        "",
        f"Hors accueil, {len(hors_accueil)} pages : chaque page est décidée par une seule voie.",
        "",
        "| Mesure | Résultat |",
        "|---|---|",
        *(f"| Décidé par : {source or 'aucun (page sans texte ni règle)'}, hors accueil "
          f"| {_part(e.justes, e.total)} |"
          for source, e in par_source.items()),
        "| Témoin, hors accueil : modèle seul entraîné sur les annotations "
        f"| {_part(plafond.justes, plafond.total)} |",
    ]
    return "\n".join(lignes) + "\n", modele


def _entrainer() -> int:
    if not CORPUS.exists():
        print("Corpus absent : lancer d'abord `python -m src.modeles corpus`.", file=sys.stderr)
        return 1
    rapport, modele = _rapport(_lire(CORPUS))
    joblib.dump({"modele": modele, "sklearn": sklearn.__version__}, MODELE)
    RAPPORT.write_text(rapport, encoding="utf-8")
    print(rapport)
    print(f"Modèle écrit : {MODELE}\nÉvaluation écrite : {RAPPORT}")
    return 0


def _predire(contenu: Path) -> int:
    if not MODELE.exists():
        print("Modèle absent : lancer d'abord `python -m src.modeles entrainer`.", file=sys.stderr)
        return 1
    charge = joblib.load(MODELE)  # fichier produit localement ; ne pas en charger d'autre origine
    if charge["sklearn"] != sklearn.__version__:
        print("Modèle créé avec une autre version de scikit-learn : le réentraîner.", file=sys.stderr)
        return 1
    modele = charge["modele"]

    site = _lire(contenu).drop(columns=COLONNES + _ANCIENNES, errors="ignore")
    analysees = site[site["mots"] != ""]
    predictions = classer(modele, analysees)
    ajouts = pd.DataFrame("", index=site.index, columns=COLONNES)  # vide = page non analysée
    ajouts.loc[analysees.index, "type_de_page"] = predictions["type"]
    ajouts.loc[analysees.index, "type_confiance"] = [
        "" if pd.isna(c) else f"{c:.2f}" for c in predictions["confiance"]
    ]
    ajouts.loc[analysees.index, "type_source"] = predictions["source"]
    provisoire = contenu.with_name(contenu.name + ".tmp")
    pd.concat([site, ajouts], axis=1).to_csv(provisoire, index=False, encoding="utf-8")
    provisoire.replace(contenu)

    print(f"Pages classées : {(predictions['type'] != NON_CLASSEE).sum()} / {len(site)}")
    for type_page, nombre in predictions["type"].value_counts().items():
        print(f"  {nombre:>6}  {type_page}")
    vectoriseur = modele.named_steps["tfidf"]
    mots = [t for texte in textes(analysees) for t in vectoriseur.analyzer(texte) if " " not in t]
    connus = sum(m in vectoriseur.vocabulary_ for m in mots)
    print(f"Mots du site connus du modèle : {_part(connus, len(mots))}")
    print(f"Colonnes {', '.join(COLONNES)} ajoutées à {contenu}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.modeles", description="Classifieur de type de page."
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("corpus", help="télécharge et convertit le corpus public WCXB")
    actions.add_parser("entrainer", help="entraîne, évalue et enregistre le modèle")
    prediction = actions.add_parser("predire", help="ajoute le type de page au CSV d'un site")
    prediction.add_argument("--contenu", type=Path, required=True, help="CSV de l'étape 2")
    args = parser.parse_args(argv)

    if args.action == "corpus":
        try:
            telecharger(Path("data/wcxb"))
        except (OSError, subprocess.CalledProcessError) as erreur:
            print(f"Téléchargement impossible (git est-il installé ?) : {erreur}", file=sys.stderr)
            return 1
        ecrites, sans_url = convertir(Path("data/wcxb"), CORPUS)
        print(f"Corpus écrit : {CORPUS} ({ecrites} pages ; {sans_url} écartées car sans URL)")
        return 0
    if args.action == "entrainer":
        return _entrainer()
    try:
        return _predire(args.contenu)
    except (OSError, KeyError) as erreur:
        parser.error(f"contenu illisible : {erreur}")


if __name__ == "__main__":
    sys.exit(main())
