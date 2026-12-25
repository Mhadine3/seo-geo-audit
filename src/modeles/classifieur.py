"""Classifieur de type de page : TF-IDF (uni + bigrammes) + régression logistique.

La règle passe d'abord, le modèle ne décide que des pages sans règle (`classer`). L'accueil est
reconnu par son URL seulement : son texte ressemble à celui d'une page de service ou de
catégorie, et l'apprendre au modèle brouillait ces deux types.

Contre les fuites :
- étiquettes d'entraînement issues des seules règles de `regles.py` ;
- entrée du modèle : le texte seul. L'URL et les compteurs, que lisent les règles, ne lui
  sont pas donnés : il les recopierait au lieu d'apprendre à quoi ressemble une page ;
- aucun domaine commun entre entraînement et test (deux pages d'un même site partagent leur
  gabarit), aucun texte en double ;
- vocabulaire, IDF et réglages appris sur l'entraînement seul (validation croisée par
  domaine) ; aucun réglage n'est choisi sur le lot de test.
"""

from __future__ import annotations

from dataclasses import dataclass
from inspect import signature
from urllib.parse import urlsplit

import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GridSearchCV, StratifiedGroupKFold
from sklearn.pipeline import Pipeline

from ..extraction.tfidf import Analyseur, ConfigTfidf
from .regles import TYPES, etiqueter

NON_CLASSEE = "non classée"  # page sans texte : le modèle n'a rien à lire
# scikit-learn 1.10 remplace C par alpha = 1/C : mêmes valeurs, mêmes résultats.
_REGULARISATION = (
    {"regression__alpha": [1.0, 0.1, 0.01]}
    if "alpha" in signature(LogisticRegression).parameters
    else {"regression__C": [1.0, 10.0, 100.0]}
)
GRILLE = {"tfidf__min_df": [2, 5], **_REGULARISATION}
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


def entrainer(pages: pd.DataFrame, colonne: str) -> GridSearchCV:
    """Réglages choisis par validation croisée (F1 macro), sans jamais couper un domaine."""
    pages = pages[~pages[colonne].isin(["", "accueil"])]
    recherche = GridSearchCV(
        _pipeline(), GRILLE, scoring="f1_macro", n_jobs=-1,
        cv=StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=0),
    )
    return recherche.fit(textes(pages), pages[colonne], groups=pages["domaine"])


def predire(modele, pages: pd.DataFrame) -> pd.DataFrame:
    """Colonnes `type` et `confiance` (probabilité du type retenu, non calibrée)."""
    resultat = pd.DataFrame({"type": NON_CLASSEE, "confiance": float("nan")}, index=pages.index)
    lisibles = pages[pages["mots"].astype(int) > 0]
    if len(lisibles):
        probabilites = modele.predict_proba(textes(lisibles))
        resultat.loc[lisibles.index, "type"] = modele.classes_[probabilites.argmax(axis=1)]
        resultat.loc[lisibles.index, "confiance"] = probabilites.max(axis=1)
    return resultat


def classer(modele, pages: pd.DataFrame) -> pd.DataFrame:
    """Colonnes `type`, `source` (« règle » ou « modèle ») et `confiance` (modèle seul)."""
    regles = pd.Series([etiqueter(p) or "" for p in pages.to_dict("records")], index=pages.index)
    resultat = predire(modele, pages).assign(source="modèle")
    resultat.loc[resultat["type"] == NON_CLASSEE, "source"] = ""
    avec_regle = regles != ""
    resultat.loc[avec_regle, "type"] = regles[avec_regle]
    resultat.loc[avec_regle, "source"] = "règle"
    resultat.loc[avec_regle, "confiance"] = float("nan")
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
