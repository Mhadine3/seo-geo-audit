"""CLI du classifieur de type de page.

python -m src.modeles corpus                               télécharge et convertit le corpus
python -m src.modeles entrainer                            modèle anglais (WCXB), réglages
                                                           fixes : entraîne, évalue, enregistre
python -m src.modeles entrainer --langue fr --corpus data/corpus_fr.csv
                                                           modèle français, réglages fixes
python -m src.modeles predire --contenu data/contenu_x.csv ajoute le type au CSV du site ; le
                                                           routeur de langue choisit le modèle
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
    NON_CLASSEE, REGLAGES_EN, REGLAGES_FR, Evaluation, classer, entrainer_fixe, evaluer, predire,
    separer, separer_fr, textes,
)
from .corpus import convertir, telecharger
from ..plateformes.profils import INCONNUE
from ..plateformes.reconnaissance import ArchiveSite, gabarit as lire_gabarit, plateforme_du_site
from .familles import FAMILLES, INDETERMINEE, contexte_site, famille, famille_declaree_par_sitemap
from .regles import TYPES

CORPUS = Path("data/corpus_wcxb.csv")
MODELE = Path("data/modele_type_page.joblib")
RAPPORT = Path("data/evaluation_type_page.md")
CORPUS_FR = Path("data/corpus_fr.csv")
MODELE_FR = Path("data/modele_type_page_fr.joblib")
RAPPORT_FR = Path("data/evaluation_type_page_fr.md")
COLONNES = ["type_de_page", "type_source", "type_confiance", "type_langue", "type_modele",
            "type_langue_repli"]
_ANCIENNES = ["type_regle"]
FAMILLES_COLONNES = ["famille", "famille_source", "plateforme", "gabarit"]  # calculées après les types : `predire` les retire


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
    modele = entrainer_fixe(entrainement, "regle", REGLAGES_EN)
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
    temoin = entrainer_fixe(entrainement, "reference", REGLAGES_EN)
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
        f"- Réglages fixés d'avance, sans recherche : {REGLAGES_EN}",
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


def _rapport_fr(corpus: pd.DataFrame) -> tuple[str, object]:
    entrainement, test, ecartees = separer_fr(corpus)
    modele = entrainer_fixe(entrainement, "etiquette", REGLAGES_FR)
    etiquetees = entrainement[~entrainement["etiquette"].isin(["", "accueil"])]
    classement = classer(modele, test)
    evaluation = evaluer(test["etiquette"], classement["type"])
    effectifs = etiquetees["etiquette"].value_counts()
    lignes = [
        "# Évaluation du modèle français de type de page",
        "",
        "Corpus français étiqueté par vérité terrain (structure d'URL du site, pages nommées), "
        "jamais par le modèle ni par les règles de classification.",
        "",
        "## Données",
        "",
        f"- Entraînement : {len(etiquetees)} pages, {etiquetees['domaine'].nunique()} domaines",
        "- Par type : " + ", ".join(f"{t} {effectifs.get(t, 0)}" for t in TYPES if t != "accueil"),
        *(f"- Écartées de l'entraînement, {motif} : {n}" for motif, n in ecartees.items()),
        f"- Test réservé : {len(test)} pages ; domaines communs avec l'entraînement : "
        f"{len(set(test['domaine']) & set(etiquetees['domaine']))} (même gabarit de site : "
        "score probablement optimiste)",
        f"- Réglages fixés d'avance, sans recherche : {REGLAGES_FR}",
        "",
        "## Test réservé (règles, puis ce modèle)",
        "",
        f"**Accuracy : {_part(evaluation.justes, evaluation.total)}**",
        "",
        *_matrice(evaluation),
    ]
    return "\n".join(lignes) + "\n", modele


def _entrainer(langue: str, corpus: Path | None, sortie: Path | None) -> int:
    corpus = corpus or (CORPUS_FR if langue == "fr" else CORPUS)
    sortie = sortie or (MODELE_FR if langue == "fr" else MODELE)
    rapport_chemin = sortie.with_name(
        (RAPPORT_FR if langue == "fr" else RAPPORT).name if sortie in (MODELE, MODELE_FR)
        else f"evaluation_{sortie.stem}.md"
    )
    if not corpus.exists():
        aide = "`python -m src.modeles corpus`" if langue == "en" else "le corpus français"
        print(f"Corpus absent : {corpus} (préparer d'abord {aide}).", file=sys.stderr)
        return 1
    rapport, modele = (_rapport_fr if langue == "fr" else _rapport)(_lire(corpus))
    joblib.dump({"modele": modele, "sklearn": sklearn.__version__}, sortie)
    rapport_chemin.write_text(rapport, encoding="utf-8")
    print(rapport)
    print(f"Modèle écrit : {sortie}\nÉvaluation écrite : {rapport_chemin}")
    return 0


def _charger(chemin: Path):
    charge = joblib.load(chemin)  # fichier produit localement ; ne pas en charger d'autre origine
    if charge["sklearn"] != sklearn.__version__:
        raise ValueError(f"{chemin} : créé avec une autre version de scikit-learn, le réentraîner")
    return charge["modele"]


def _predire(contenu: Path) -> int:
    if not MODELE.exists():
        print("Modèle absent : lancer d'abord `python -m src.modeles entrainer`.", file=sys.stderr)
        return 1
    try:
        modeles = {"en": _charger(MODELE)}
        if MODELE_FR.exists():
            modeles["fr"] = _charger(MODELE_FR)
    except ValueError as erreur:
        print(erreur, file=sys.stderr)
        return 1
    if "fr" not in modeles:
        print(f"Modèle français absent ({MODELE_FR}) : toutes les pages vont au modèle anglais.")

    site = _lire(contenu).drop(columns=COLONNES + _ANCIENNES + FAMILLES_COLONNES, errors="ignore")
    analysees = site[site["mots"] != ""]
    inventaire = contenu.with_name(f"inventaire_{contenu.stem.removeprefix('contenu_')}.csv")
    try:  # sitemap d'origine de chaque URL ; la colonne n'est pas ajoutée au contenu
        origines = _lire(inventaire).drop_duplicates("url").set_index("url")["sitemap_origine"]
        analysees = analysees.assign(sitemap_origine=analysees["url"].map(origines).fillna(""))
    except (OSError, KeyError):
        print(f"Inventaire ou colonne sitemap_origine absents ({inventaire}) : "
              "le type déclaré par le sitemap n'est pas utilisé.")
    predictions = classer(modeles, analysees)
    ajouts = pd.DataFrame("", index=site.index, columns=COLONNES)  # vide = page non analysée
    ajouts.loc[analysees.index, "type_de_page"] = predictions["type"]
    ajouts.loc[analysees.index, "type_confiance"] = [
        "" if pd.isna(c) else f"{c:.2f}" for c in predictions["confiance"]
    ]
    ajouts.loc[analysees.index, "type_source"] = predictions["source"]
    ajouts.loc[analysees.index, "type_langue"] = predictions["langue"]
    ajouts.loc[analysees.index, "type_modele"] = predictions["modele"]
    ajouts.loc[analysees.index, "type_langue_repli"] = predictions["repli"]
    provisoire = contenu.with_name(contenu.name + ".tmp")
    pd.concat([site, ajouts], axis=1).to_csv(provisoire, index=False, encoding="utf-8")
    provisoire.replace(contenu)

    print(f"Pages classées : {(predictions['type'] != NON_CLASSEE).sum()} / {len(site)}")
    for type_page, nombre in predictions["type"].value_counts().items():
        print(f"  {nombre:>6}  {type_page}")
    chemin_modele = predictions["source"] == "modèle"
    print(f"Pages décidées par le sitemap : {int((predictions['source'] == 'sitemap').sum())} / {len(analysees)}")
    print(f"Pages décidées par une règle : {int((predictions['source'] == 'règle').sum())} / {len(analysees)}")
    print(f"Pages décidées par un modèle : {int(chemin_modele.sum())} / {len(analysees)}")
    for langue, nombre in predictions.loc[chemin_modele, "modele"].value_counts().items():
        print(f"  {nombre:>6}  modèle {langue}")
    for repli, nombre in predictions.loc[chemin_modele & (predictions["repli"] != ""), "repli"].value_counts().items():
        print(f"  {nombre:>6}  repli : {repli}")
    for langue, modele in modeles.items():
        pages_langue = analysees[chemin_modele & (predictions["modele"] == langue)]
        vectoriseur = modele.named_steps["tfidf"]
        mots = [t for texte in textes(pages_langue) for t in vectoriseur.analyzer(texte) if " " not in t]
        if mots:
            connus = sum(m in vectoriseur.vocabulary_ for m in mots)
            print(f"Mots connus du modèle {langue} (pages qu'il décide) : {_part(connus, len(mots))}")
    print(f"Colonnes {', '.join(COLONNES)} ajoutées à {contenu}")
    return 0


def _familles(contenu: Path) -> int:
    """Ajoute `famille` et `famille_source` (types inchangés) ; lit l'inventaire voisin."""
    site = _lire(contenu).drop(columns=FAMILLES_COLONNES, errors="ignore")
    if "type_de_page" not in site.columns:
        print(f"{contenu} : lancer d'abord `python -m src.modeles predire`.", file=sys.stderr)
        return 1
    inventaire = contenu.with_name(f"inventaire_{contenu.stem.removeprefix('contenu_')}.csv")
    origines, urls = pd.Series(dtype=str), list(site["url"])
    try:
        liste = _lire(inventaire)
        origines, urls = liste.drop_duplicates("url").set_index("url")["sitemap_origine"], list(liste["url"])
    except (OSError, KeyError):
        print(f"Inventaire ou colonne sitemap_origine absents ({inventaire}) : "
              "structure du sitemap non utilisée, CMS lu sur les pages du contenu.")
    nom_site = contenu.stem.removeprefix("contenu_")
    archive = ArchiveSite(contenu.parent, nom_site)
    plateforme = plateforme_du_site(archive) if archive else INCONNUE
    if not archive:
        print(f"HTML archivé absent ({archive.index}) : plateforme inconnue, ni gabarit ni conflit.")
    contexte = contexte_site(urls, plateforme)
    analysees = site["mots"] != ""
    ajouts = pd.DataFrame("", index=site.index, columns=FAMILLES_COLONNES)  # vide = page non analysée
    conflits = []
    for ligne in site.index[analysees]:
        url = site.at[ligne, "url"]
        page = {**site.loc[ligne].to_dict(), "sitemap_origine": origines.get(url, "")}
        lu, par_gabarit, force = lire_gabarit(
            plateforme, url, archive.html(url) if plateforme != INCONNUE else None)
        page["gabarit_famille"], page["gabarit_force"] = par_gabarit, force
        nom_famille, source = famille(page, contexte)
        ajouts.loc[ligne] = [nom_famille, source, plateforme, lu]
        declaree = famille_declaree_par_sitemap(page)
        if source == "gabarit" and force == "fort" and declaree and declaree != par_gabarit:  # le gabarit fort décide ; on le note
            conflits.append([url, plateforme, lu, par_gabarit, declaree])
    pd.DataFrame(conflits, columns=["url", "plateforme", "gabarit", "famille_gabarit", "famille_sitemap"]).to_csv(
        contenu.with_name("conflits_plateforme.csv"), index=False, encoding="utf-8")
    provisoire = contenu.with_name(contenu.name + ".tmp")
    pd.concat([site, ajouts], axis=1).to_csv(provisoire, index=False, encoding="utf-8")
    provisoire.replace(contenu)
    n = int(analysees.sum())
    print(f"Familles : {n} pages analysées" + (" (site PrestaShop)" if contexte["prestashop"] else "")
          + f", plateforme {plateforme}, {len(conflits)} conflit(s) gabarit / sitemap")
    for nom in (*FAMILLES, INDETERMINEE):
        print(f"  {int((ajouts['famille'] == nom).sum()):>6}  {nom}")
    for source, nombre in ajouts.loc[analysees, "famille_source"].value_counts().items():
        print(f"  {nombre:>6}  source : {source or 'aucune'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.modeles", description="Classifieur de type de page."
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("corpus", help="télécharge et convertit le corpus public WCXB")
    entrainement = actions.add_parser("entrainer", help="entraîne, évalue et enregistre un modèle")
    entrainement.add_argument(
        "--langue", choices=["en", "fr"], default="en",
        help="en : corpus WCXB ; fr : corpus français (colonnes lot, etiquette) ; réglages "
        "fixés d'avance dans les deux cas (défaut : %(default)s)",
    )
    entrainement.add_argument("--corpus", type=Path, help=f"défaut : {CORPUS} ou {CORPUS_FR}")
    entrainement.add_argument("--sortie", type=Path, help=f"défaut : {MODELE} ou {MODELE_FR}")
    prediction = actions.add_parser("predire", help="ajoute le type de page au CSV d'un site")
    prediction.add_argument("--contenu", type=Path, required=True, help="CSV de l'étape 2")
    quatre = actions.add_parser("familles", help="ajoute famille et famille_source au CSV d'un site")
    quatre.add_argument("--contenu", type=Path, required=True, help="CSV de l'étape 2, déjà passé par predire")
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
        return _entrainer(args.langue, args.corpus, args.sortie)
    try:
        return _familles(args.contenu) if args.action == "familles" else _predire(args.contenu)
    except (OSError, KeyError) as erreur:
        parser.error(f"contenu illisible : {erreur}")


if __name__ == "__main__":
    sys.exit(main())
