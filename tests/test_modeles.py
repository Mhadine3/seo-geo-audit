"""Règles, séparation sans fuite, évaluation et ajout de la colonne au CSV.

Le mini-corpus est fabriqué : il vérifie la mécanique, pas la qualité du modèle. Les chiffres
de qualité viennent de `python -m src.modeles entrainer`, sur de vraies pages.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import joblib
import pandas as pd
import sklearn

from src.modeles import __main__ as cli
from src.modeles.classifieur import (
    NON_CLASSEE, _pipeline, classer, domaine, evaluer, predire, separer, textes,
)
from src.modeles.regles import etiqueter


def page(url, texte="un texte", mots=500, montants=0, cta="", **autres):
    return {
        "url": url, "titre": "", "meta_description": "", "texte": texte, "mots": str(mots),
        "montants_nombre": str(montants), "prix": "oui" if montants else "non", "cta": cta,
        "cta_nombre": str(len(cta.split(" | ")) if cta else 0), **autres,
    }


class TestRegles(unittest.TestCase):
    def test_chaque_regle(self):
        achat = "Ajouter au panier"
        cas = [
            ("accueil", page("https://x.fr/")),
            ("accueil", page("https://x.fr/fr/?utm_source=a&gclid=b")),
            (None, page("https://x.fr/?p=12")),
            ("autre", page("https://x.fr/contact")),
            ("autre", page("https://x.fr/docs/installer")),
            ("autre", page("https://x.fr/t/mon-sujet/1234")),
            # pages utilitaires : connexion, panier, erreur, inscription, nom découpé
            ("autre", page("https://x.fr/PBUserLogin.asp?CCode=33")),
            ("autre", page("https://x.fr/PBShoppingCart.asp?PBMInit=1", montants=1)),
            ("autre", page("https://x.fr/BrowserError.asp?ErrCode=2")),
            ("autre", page("https://x.fr/fr/12-panier")),
            ("autre", page("https://x.fr/connexion")),
            ("autre", page("https://x.fr/mon-compte/inscription")),
            ("autre", page("https://x.fr/sign-up")),
            ("autre", page("https://x.fr/error-404")),
            (None, page("https://x.fr/panier-osier-tresse")),  # un produit nommé « panier »
            ("produit", page("https://x.fr/products/savon", montants=1)),
            ("produit", page("https://x.fr/collections/bain/products/savon", montants=1)),
            ("produit", page("https://x.fr/savon-noir", montants=2, cta=achat, offre_principale="oui")),
            # une offre principale reste un produit, même entourée de suggestions
            ("produit", page("https://x.fr/fr/gamme/731-savon.html", mots=250, montants=19,
                             offre_principale="oui", offres_meme_niveau="18")),
            (None, page("https://x.fr/savon-noir", montants=2, cta=achat)),  # pas d'offre principale
            (None, page("https://x.fr/products/logiciel")),  # ni prix ni bouton d'achat
            ("catégorie", page("https://x.fr/collections/bain", montants=30, cta=achat)),
            ("catégorie", page("https://x.fr/blog")),
            ("catégorie", page("https://x.fr/savons-c102x35", mots=480, montants=9, cta=achat,
                               offres_meme_niveau="9")),
            ("catégorie", page("https://x.fr/maison", mots=150, montants=2, offres_meme_niveau="2")),
            (None, page("https://x.fr/savons", mots=400, montants=20)),  # montants seuls
            (None, page("https://x.fr/guide-des-prix", mots=4000, montants=20, offres_meme_niveau="3")),
            (None, page("https://x.fr/maison", mots=150, montants=1, offres_meme_niveau="1")),
            (None, page("https://x.fr/services/abonnements", mots=150, montants=3,
                        offres_meme_niveau="3", cta=achat)),
            ("éditorial", page("https://x.fr/blog/choisir-son-savon")),
            ("éditorial", page("https://x.fr/2025/03/savon.html")),
            (None, page("https://x.fr/blog/court", mots=50)),
            ("service", page("https://x.fr/services/audit-seo")),
            ("service", page("https://x.fr/conseil-seo-services")),
            ("service", page("https://x.fr/waf", cta="Contactez-nous | Demander une démo")),
            (None, page("https://x.fr/waf", cta="Contactez-nous")),  # un seul bouton
            (None, page("https://x.fr/waf", mots=3000, cta="Contactez-nous | Demander une démo")),
            (None, page("https://x.fr/a-propos")),
        ]
        for attendu, entree in cas:
            self.assertEqual(etiqueter(entree), attendu, entree["url"])


class TestSeparation(unittest.TestCase):
    def test_domaine(self):
        self.assertEqual(domaine("https://blog.exemple.co.uk/a"), "exemple.co.uk")
        self.assertEqual(domaine("https://www.exemple.fr/"), "exemple.fr")

    def test_aucun_domaine_ni_texte_commun(self):
        corpus = pd.DataFrame([
            page("https://a.fr/1", "alpha", lot="dev"),
            page("https://blog.b.fr/1", "beta", lot="dev"),  # b.fr est dans le test
            page("https://c.fr/1", "gamma", lot="dev"),  # même texte que dans le test
            page("https://d.fr/1", "", mots=0, lot="dev"),
            page("https://www.b.fr/2", "delta", lot="test"),
            page("https://e.fr/1", "gamma", lot="test"),
        ])
        entrainement, test, ecartees = separer(corpus)
        self.assertEqual(list(entrainement["url"]), ["https://a.fr/1"])
        self.assertEqual(len(test), 2)
        self.assertEqual(list(ecartees.values()), [1, 1, 1])


class TestEvaluation(unittest.TestCase):
    def test_accuracy_et_confusion(self):
        attendu = pd.Series(["produit", "produit", "service", "autre"])
        predit = pd.Series(["produit", "catégorie", "service", NON_CLASSEE])
        evaluation = evaluer(attendu, predit)
        self.assertEqual((evaluation.justes, evaluation.total), (2, 4))  # non classée = erreur
        self.assertEqual(evaluation.confusion.loc["produit", "catégorie"], 1)
        self.assertEqual(int(evaluation.confusion.to_numpy().sum()), 4)


class TestPrediction(unittest.TestCase):
    def setUp(self):
        corpus = pd.DataFrame(
            [page("https://x.fr", f"ajouter panier livraison taille {i}") for i in range(5)]
            + [page("https://x.fr", f"auteur publié lecture article {i}") for i in range(5)]
        )
        self.modele = _pipeline().set_params(tfidf__min_df=1).fit(
            textes(corpus), ["produit"] * 5 + ["éditorial"] * 5
        )

    def test_l_url_n_est_pas_une_entree(self):
        pages = pd.DataFrame([page("https://x.fr/blog/a", "panier taille"),
                              page("https://x.fr/products/a", "panier taille")])
        self.assertEqual(list(predire(self.modele, pages)["type"]), ["produit", "produit"])

    def test_la_regle_passe_avant_le_modele(self):
        pages = pd.DataFrame([page("https://x.fr/services/a", "panier taille"),
                              page("https://x.fr/a", "panier taille")])
        resultat = classer(self.modele, pages)
        self.assertEqual(list(resultat["type"]), ["service", "produit"])
        self.assertEqual(list(resultat["source"]), ["règle", "modèle"])

    def test_colonnes_ajoutees_au_csv_sans_rien_perdre(self):
        with tempfile.TemporaryDirectory() as dossier:
            contenu, modele = Path(dossier, "contenu_x.csv"), Path(dossier, "m.joblib")
            avant = pd.DataFrame([
                page("https://x.fr/products/a", "ajouter panier", montants=1),
                page("https://x.fr/b", "null", mots=0),
                page("https://x.fr/c", "", mots=""),
            ])
            avant.to_csv(contenu, index=False)
            joblib.dump({"modele": self.modele, "sklearn": sklearn.__version__}, modele)
            with mock.patch.object(cli, "MODELE", modele), contextlib.redirect_stdout(io.StringIO()):
                for _ in range(2):  # relancer ne duplique pas les colonnes
                    self.assertEqual(cli.main(["predire", "--contenu", str(contenu)]), 0)
            apres = cli._lire(contenu)
        self.assertEqual(list(apres.columns), [*avant.columns, *cli.COLONNES])
        pd.testing.assert_frame_equal(apres[avant.columns], avant, check_dtype=False)
        self.assertEqual(list(apres["type_de_page"]), ["produit", NON_CLASSEE, ""])
        self.assertEqual(list(apres["type_source"]), ["règle", "", ""])


if __name__ == "__main__":
    unittest.main()
