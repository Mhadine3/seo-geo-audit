"""Mots-clés par section d'URL, à partir du CSV de contenu de l'étape 2."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from .tfidf import ConfigTfidf, calculer_tfidf

# Valeurs de programmation affichées hors balises de code (étiquettes de type, prose technique).
# Liste volontairement courte : « string » ou « table » peuvent être de vrais mots-clés.
LITTERAUX_CODE = frozenset({"null", "true", "false", "undefined", "nan", "nil"})
SITE_ENTIER = "(site entier)"
COLONNES = [
    "section", "type", "rang", "terme",
    "pages_avec_terme", "pages_section",  # à lire ensemble : 3 pages sur 6
    "pages_avec_terme_site", "pages_site",
    "occurrences", "tfidf_moyen",
]


def charger_contenu(chemin: Path) -> tuple[pd.DataFrame, int]:
    """Renvoie (pages analysées, nombre de lignes écartées car sans contenu mesuré)."""
    # keep_default_na=False : un texte « null » ou « NA » est un texte, pas une valeur absente.
    lignes = pd.read_csv(chemin, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    manquantes = {"url", "section", "mots", "texte"} - set(lignes.columns)
    if manquantes:
        raise ValueError(f"colonnes manquantes : {', '.join(sorted(manquantes))}")
    if lignes["url"].duplicated().any():
        raise ValueError("une même URL apparaît sur plusieurs lignes")
    analysees = lignes[lignes["mots"] != ""].reset_index(drop=True)
    return analysees, len(lignes) - len(analysees)


def mots_cles_par_section(
    pages: pd.DataFrame, config: ConfigTfidf = ConfigTfidf(), top: int = 20
) -> pd.DataFrame:
    """Les `top` mots et les `top` bigrammes de chaque section, et du site entier.

    Classement : TF-IDF moyen du terme sur toutes les pages de la section (0 pour une page
    qui ne le porte pas). L'IDF est calculé sur le site entier. Les termes sans aucune
    lettre (« 01 », « 2026 ») ne sont pas des mots-clés et sont écartés du tableau.
    """
    scores = calculer_tfidf(dict(zip(pages["url"], pages["texte"])), config)
    scores = scores[scores["terme"].str.contains(r"[^\W\d_]", regex=True)]
    if scores.empty:
        return pd.DataFrame(columns=COLONNES)
    scores = scores.assign(section=scores["page"].map(pages.set_index("url")["section"]))

    effectifs = pages["section"].value_counts()
    effectifs[SITE_ENTIER] = len(pages)
    pages_site = scores.groupby("terme")["page"].size()

    tableau = (
        pd.concat([scores.assign(section=SITE_ENTIER), scores])
        .groupby(["section", "terme"], as_index=False)
        .agg(pages_avec_terme=("page", "size"), occurrences=("occurrences", "sum"),
             tfidf_total=("tfidf", "sum"))
    )
    tableau["pages_section"] = tableau["section"].map(effectifs)
    tableau["pages_avec_terme_site"] = tableau["terme"].map(pages_site)
    tableau["pages_site"] = len(pages)
    tableau["tfidf_moyen"] = (tableau["tfidf_total"] / tableau["pages_section"]).round(6)
    tableau["type"] = tableau["terme"].str.contains(" ").map({True: "bigramme", False: "mot"})

    # Site entier d'abord, puis les sections des plus fournies aux moins fournies.
    ordre = sorted(effectifs.index, key=lambda s: (s != SITE_ENTIER, -effectifs[s], s))
    tableau["_section"] = tableau["section"].map({s: i for i, s in enumerate(ordre)})
    tableau["_type"] = tableau["type"].map({"mot": 0, "bigramme": 1})
    tableau = tableau.sort_values(
        ["_section", "_type", "tfidf_moyen", "pages_avec_terme", "terme"],
        ascending=[True, True, False, False, True],
        ignore_index=True,
    )
    tableau["rang"] = tableau.groupby(["section", "type"]).cumcount() + 1
    return tableau.loc[tableau["rang"] <= top, COLONNES].reset_index(drop=True)


def _part(nombre: int, total: int) -> str:
    return f"{nombre}/{total} ({100 * nombre / total:.0f} %)"


def resumer(
    tableau: pd.DataFrame, pages: pd.DataFrame, ecartees: int, site: str,
    langues: tuple[str, ...], top: int = 10,
) -> str:
    """Résumé Markdown du tableau. Chaque pourcentage suit son effectif."""
    vides = int((pages["mots"] == "0").sum())
    sortie = [
        f"# Mots-clés — {site}",
        "",
        f"- Pages analysées : {len(pages)}"
        + (f", dont {vides} sans texte visible" if vides else ""),
        f"- Pages écartées (redirection, erreur, non-HTML) : {ecartees}",
        "- Code (`pre`, `code`) exclu du texte ; littéraux écartés : "
        + ", ".join(sorted(LITTERAUX_CODE)),
        f"- Stopwords appliqués : {', '.join(langues) or 'aucun'}",
        "- Classement par TF-IDF moyen sur les pages de la section. « Pages » : pages qui "
        "portent le terme / pages analysées.",
    ]
    for section, bloc in tableau.groupby("section", sort=False):
        effectif = int(bloc["pages_section"].iloc[0])
        site_entier = section == SITE_ENTIER
        nom = "Site entier" if site_entier else f"Section `{section}`"
        sortie += ["", f"## {nom} — {effectif} page{'s' if effectif > 1 else ''}"]
        if effectif == 1:
            sortie += ["", "Une seule page : ces termes décrivent cette page, pas une tendance."]
        for type_terme, titre in (("mot", "Mot"), ("bigramme", "Bigramme")):
            termes = bloc[(bloc["type"] == type_terme) & (bloc["rang"] <= top)]
            if termes.empty:
                continue
            entete = [titre, "Pages" if site_entier else "Pages de la section"]
            entete += [] if site_entier else ["Pages du site"]
            entete += ["Occurrences", "TF-IDF moyen"]
            sortie += ["", f"| {' | '.join(entete)} |", "|---" * len(entete) + "|"]
            for t in termes.itertuples():
                cellules = [t.terme, _part(t.pages_avec_terme, t.pages_section)]
                if not site_entier:
                    cellules.append(_part(t.pages_avec_terme_site, t.pages_site))
                cellules += [str(t.occurrences), f"{t.tfidf_moyen:.3f}"]
                sortie.append(f"| {' | '.join(cellules)} |")
    return "\n".join(sortie) + "\n"
