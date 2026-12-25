"""TF-IDF (unigrammes + bigrammes) sur des textes de pages. Calcul déterministe, sans LLM."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import CountVectorizer, TfidfTransformer

from ..collecte.signaux import PRIX

DOSSIER_STOPWORDS = Path(__file__).parent / "stopwords"
# Un bigramme ne franchit ni un bloc (« | », écrit par l'étape 2) ni une fin de phrase.
_FRONTIERE = re.compile(r"\s\|\s|[.!?;:…]\s")
COLONNES = ["page", "terme", "occurrences", "tfidf"]


@dataclass(frozen=True)
class ConfigTfidf:
    """`langues` : fichiers de `stopwords/` à appliquer, ex. ("fr",), ("en",) ou ("fr", "en")."""

    langues: tuple[str, ...] = ("fr", "en")
    stopwords_supplementaires: frozenset[str] = frozenset()
    ngrammes: tuple[int, int] = (1, 2)
    min_pages: int = 1  # un terme doit apparaître dans au moins N pages
    # Montants (« 4,90 EUR », « € 3,00 ») retirés avant découpage : sinon « 90 eur » ou
    # « 00 eur » deviennent des mots-clés. Le montant laisse une frontière de bloc.
    retirer_prix: bool = True


def _normaliser(texte: str) -> str:
    return unicodedata.normalize("NFC", texte).lower()


def charger_stopwords(langue: str) -> frozenset[str]:
    """Lit `stopwords/<langue>.txt` (mots séparés par des espaces, `#` = commentaire)."""
    disponibles = {f.stem: f for f in DOSSIER_STOPWORDS.glob("*.txt")}
    if langue not in disponibles:
        raise ValueError(f"Langue inconnue : {langue!r} (disponibles : {sorted(disponibles)})")
    lignes = disponibles[langue].read_text(encoding="utf-8").splitlines()
    return frozenset(
        mot for ligne in lignes for mot in _normaliser(ligne.split("#", 1)[0]).split()
    )


class Analyseur:
    """Découpe un texte en n-grammes, sans franchir une phrase ni un bloc."""

    def __init__(self, config: ConfigTfidf):
        mots_vides = {_normaliser(mot) for mot in config.stopwords_supplementaires}
        for langue in config.langues:
            mots_vides |= charger_stopwords(langue)
        self._phrase = CountVectorizer(
            preprocessor=_normaliser,
            stop_words=sorted(mots_vides) or None,
            ngram_range=config.ngrammes,
        ).build_analyzer()
        self._retirer_prix = config.retirer_prix

    def __call__(self, texte: str) -> list[str]:
        # getattr : un modèle enregistré avant cette option n'a pas l'attribut (prix gardés).
        if getattr(self, "_retirer_prix", False):
            texte = PRIX.sub(" | ", texte)
        return [t for phrase in _FRONTIERE.split(texte) for t in self._phrase(phrase)]


def calculer_tfidf(
    textes: Mapping[str, str], config: ConfigTfidf = ConfigTfidf()
) -> pd.DataFrame:
    """Score chaque terme de chaque page ; `textes` associe un identifiant (URL) à son texte.

    Formule scikit-learn : occurrences × (ln((1 + N) / (1 + df)) + 1), puis norme L2 par
    page. Un bigramme reste dans une même phrase. Les stopwords sont retirés avant les bigrammes : « huile d'argan » -> « huile argan ».
    """
    analyser = Analyseur(config)
    compteur = CountVectorizer(analyzer=analyser, min_df=config.min_pages)
    pages = list(textes)
    pages_par_terme: dict[str, int] = {}
    for texte in textes.values():
        for terme in set(analyser(texte)):
            pages_par_terme[terme] = pages_par_terme.get(terme, 0) + 1
    # scikit-learn lève une erreur sur un vocabulaire vide ; ici c'est un tableau vide.
    if not any(n >= config.min_pages for n in pages_par_terme.values()):
        return pd.DataFrame(columns=COLONNES)

    occurrences = compteur.fit_transform(textes.values())
    scores = TfidfTransformer().fit_transform(occurrences).tocoo()
    termes = compteur.get_feature_names_out()
    tableau = pd.DataFrame(
        {
            "page": [pages[i] for i in scores.row],
            "terme": termes[scores.col],
            # Lu par coordonnées : l'ordre interne des deux matrices varie selon les versions.
            "occurrences": np.asarray(occurrences[scores.row, scores.col]).ravel(),
            "tfidf": scores.data,
        },
        columns=COLONNES,
    )
    rang = {page: i for i, page in enumerate(pages)}
    return tableau.sort_values(
        ["page", "tfidf", "terme"],
        ascending=[True, False, True],
        key=lambda colonne: colonne.map(rang) if colonne.name == "page" else colonne,
        ignore_index=True,
    )
