"""Classifieur de type de page : TF-IDF (uni + bigrammes) + régression logistique.

La règle passe d'abord, le modèle ne décide que des pages sans règle (`classer`). Si la colonne
`sitemap_origine` est présente, le type déclaré par le sitemap (`sitemaps.py`) passe avant les
autres règles, sauf « accueil », « autre » et les index de dossier connus. Un modèle
par langue : sur le chemin modèle, le routeur (`langue.py`) détecte la langue de la page et
choisit le modèle ; les règles, structurelles, sont communes à toutes les langues. L'accueil est
reconnu par son URL seulement : son texte ressemble à celui d'une page de service ou de
catégorie, et l'apprendre au modèle brouillait ces deux types.

Contre les fuites :
- étiquettes d'entraînement issues des seules règles de `regles.py` ;
- entrée du modèle : le texte seul. L'URL et les compteurs, que lisent les règles, ne lui
  sont pas donnés : il les recopierait au lieu d'apprendre à quoi ressemble une page ;
- aucun domaine commun entre entraînement et test (deux pages d'un même site partagent leur
  gabarit), aucun texte en double ;
- vocabulaire et IDF appris sur l'entraînement seul ; réglages fixés d'avance, aucun n'est
  choisi sur un lot de test.
"""

from __future__ import annotations

from dataclasses import dataclass
from inspect import signature
from urllib.parse import urlsplit

import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from ..extraction.tfidf import Analyseur, ConfigTfidf
from .langue import LANGUE_DEFAUT, router
from .regles import _CATEGORIE, _EDITORIAL, _PRODUIT, _segments, TYPES, etiqueter
from .sitemaps import type_declare

NON_CLASSEE = "non classée"  # page sans texte : le modèle n'a rien à lire
# Réglages fixés d'avance, sans recherche, pour les deux langues : C = 1, min_df = 5, poids
# équilibrés. scikit-learn 1.10 remplace C par alpha = 1/C : même valeur, mêmes résultats.
_REGLAGES = {
    "tfidf__min_df": 5,
    **({"regression__alpha": 1.0} if "alpha" in signature(LogisticRegression).parameters
       else {"regression__C": 1.0}),
    "regression__class_weight": "balanced",
}
REGLAGES_EN = dict(_REGLAGES)
REGLAGES_FR = dict(_REGLAGES)
_SECONDS_NIVEAUX = {"ac", "co", "com", "edu", "gov", "net", "org"}


def domaine(url: str) -> str:
    """Domaine enregistrable approché : blog.exemple.co.uk -> exemple.co.uk."""
    parties = (urlsplit(url).hostname or "").split(".")
    taille = 3 if len(parties[-1]) == 2 and parties[-2:-1] and parties[-2] in _SECONDS_NIVEAUX else 2
    return ".".join(parties[-taille:])


def textes(pages: pd.DataFrame) -> pd.Series:
    """Entrée du modèle : titre, meta description et texte visible (H1 et H2 compris)."""
    return pages["titre"] + " | " + pages["meta_description"] + " | " + pages["texte"]


def _pipeline() -> Pipeline:
    return Pipeline([
        # Pas de stopwords retirés : « our », « you », « how » distinguent les types de page.
        # Montants gardés : entrée du modèle inchangée par le nettoyage des mots-clés.
        ("tfidf", TfidfVectorizer(
            analyzer=Analyseur(ConfigTfidf(langues=(), retirer_prix=False)), sublinear_tf=True
        )),
        ("regression", LogisticRegression(class_weight="balanced", max_iter=2000)),
    ])


def separer(corpus: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
    """(entraînement, test, effectifs écartés). Le test est le lot `test` complet du corpus."""
    corpus = corpus.assign(
        domaine=corpus["url"].map(domaine),
        regle=[etiqueter(p) or "" for p in corpus.to_dict("records")],
    )
    test = corpus[corpus["lot"] == "test"]
    dev = corpus[corpus["lot"] == "dev"]
    domaine_commun = dev["domaine"].isin(set(test["domaine"]))
    sans_texte = dev["mots"].astype(int) == 0
    doublon = dev["texte"].duplicated() | dev["texte"].isin(set(test["texte"]))
    entrainement = dev[~domaine_commun & ~sans_texte & ~doublon]
    ecartees = {
        "domaine aussi présent dans le test": int(domaine_commun.sum()),
        "sans texte": int((sans_texte & ~domaine_commun).sum()),
        "texte en double": int((doublon & ~sans_texte & ~domaine_commun).sum()),
    }
    return entrainement, test, ecartees


def separer_fr(corpus: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
    """(entraînement, test réservé, effectifs écartés) du corpus français.

    Colonnes attendues : `lot` (« entrainement », « test réservé » ou autre, ignoré) et
    `etiquette` (vérité terrain). Une page d'entraînement est écartée si son texte est vide,
    en double, ou identique à une page du test réservé.
    """
    test = corpus[corpus["lot"] == "test réservé"]
    candidates = corpus[corpus["lot"] == "entrainement"]
    sans_texte = candidates["mots"].astype(int) == 0
    doublon = candidates["texte"].duplicated() | candidates["texte"].isin(set(test["texte"]))
    entrainement = candidates[~sans_texte & ~doublon].assign(
        domaine=lambda d: d["url"].map(domaine)
    )
    ecartees = {"sans texte": int(sans_texte.sum()), "texte en double ou présent dans le test":
                int((doublon & ~sans_texte).sum())}
    return entrainement, test.assign(domaine=test["url"].map(domaine)), ecartees


def entrainer_fixe(pages: pd.DataFrame, colonne: str, reglages: dict) -> Pipeline:
    """Entraînement à réglages fixés d'avance, sans recherche."""
    pages = pages[~pages[colonne].isin(["", "accueil"])]
    return _pipeline().set_params(**reglages).fit(textes(pages), pages[colonne])


def predire(modele, pages: pd.DataFrame) -> pd.DataFrame:
    """Colonnes `type` et `confiance` (probabilité du type retenu, non calibrée)."""
    resultat = pd.DataFrame({"type": NON_CLASSEE, "confiance": float("nan")}, index=pages.index)
    lisibles = pages[pages["mots"].astype(int) > 0]
    if len(lisibles):
        probabilites = modele.predict_proba(textes(lisibles))
        resultat.loc[lisibles.index, "type"] = modele.classes_[probabilites.argmax(axis=1)]
        resultat.loc[lisibles.index, "confiance"] = probabilites.max(axis=1)
    return resultat


def classer(modeles, pages: pd.DataFrame) -> pd.DataFrame:
    """Colonnes `type`, `source` (« sitemap », « règle » ou « modèle »), `confiance` (modèle seul) et, pour
    les pages décidées par le modèle, `langue`, `modele` et `repli` (voir `langue.router`).

    `modeles` : {code de langue: modèle}, ou un modèle seul (pris comme modèle par défaut).
    """
    if not isinstance(modeles, dict):
        modeles = {LANGUE_DEFAUT: modeles}
    enregistrements = pages.to_dict("records")
    regles = pd.Series([etiqueter(p) or "" for p in enregistrements], index=pages.index)
    # Type déclaré par le sitemap d'origine, seulement si la colonne est là. « accueil » et
    # « autre » restent aux règles ; un index de dossier connu (/shop/ dans product-sitemap.xml)
    # aussi : le sitemap ne décide pas.
    declares = pd.Series("", index=pages.index)
    if "sitemap_origine" in pages.columns:
        for ligne, page, regle in zip(pages.index, enregistrements, regles):
            dossier_connu = (_segments(page["url"]) or [""])[-1] in _CATEGORIE | _PRODUIT | _EDITORIAL
            if regle not in ("accueil", "autre") and not dossier_connu:
                declares[ligne] = type_declare(page["sitemap_origine"]) or ""
    resultat = pd.DataFrame(
        {"type": NON_CLASSEE, "source": "", "confiance": float("nan"),
         "langue": "", "modele": "", "repli": ""},
        index=pages.index,
    )
    avec_regle = regles != ""
    resultat.loc[avec_regle, "type"] = regles[avec_regle]
    resultat.loc[avec_regle, "source"] = "règle"
    par_sitemap = declares != ""
    resultat.loc[par_sitemap, "type"] = declares[par_sitemap]
    resultat.loc[par_sitemap, "source"] = "sitemap"
    avec_regle = avec_regle | par_sitemap

    lisibles = pages["mots"].astype(int) > 0
    chemin_modele = ~avec_regle & lisibles
    if chemin_modele.any():
        # Langue du site : comptée sur toutes ses pages lisibles, pas seulement le chemin modèle.
        routage = router(
            textes(pages[lisibles]), pages.loc[lisibles, "url"].map(domaine), set(modeles)
        ).loc[chemin_modele[chemin_modele].index]
        resultat.loc[routage.index, ["langue", "modele", "repli"]] = routage.to_numpy()
        for langue, lignes in routage.groupby("modele").groups.items():
            prediction = predire(modeles[langue], pages.loc[lignes])
            resultat.loc[lignes, ["type", "confiance"]] = prediction[["type", "confiance"]].to_numpy()
            resultat.loc[lignes, "source"] = "modèle"
    return resultat


@dataclass(frozen=True)
class Evaluation:
    justes: int
    total: int
    confusion: pd.DataFrame  # lignes : type attendu ; colonnes : type prédit


def evaluer(attendu: pd.Series, predit: pd.Series) -> Evaluation:
    confusion = pd.crosstab(attendu, predit)
    colonnes = [*TYPES, *([NON_CLASSEE] if NON_CLASSEE in confusion.columns else [])]
    confusion = confusion.reindex(index=TYPES, columns=colonnes, fill_value=0)
    return Evaluation(int((attendu == predit).sum()), len(attendu), confusion)
