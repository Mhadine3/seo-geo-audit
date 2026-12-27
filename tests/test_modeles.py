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
from src.modeles import langue
from src.modeles import regles
from src.modeles.regles import etiqueter
from src.modeles.familles import contexte_site, famille
from src.modeles.sitemaps import structure_declaree, type_declare

FRANCAIS = ("Notre savon artisanal est fabriqué à la main dans notre atelier avec des huiles "
            "végétales, du beurre de karité et du lait d'ânesse. Il nettoie la peau en douceur, "
            "sans dessécher, et convient aux peaux sensibles comme aux peaux sèches. Nous le "
            "faisons sécher pendant six semaines avant de l'envoyer.")
ANGLAIS = ("Our coffee is roasted by hand in small batches every week, then shipped the same day "
           "so that it reaches you fresh. In this guide we explain how to dial in your espresso "
           "grinder at home, which ratio to start with, and how to adjust the grind size when "
           "the shot runs too fast or too slow.")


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

    def test_un_modele_par_langue(self):
        francais = _pipeline().set_params(tfidf__min_df=1).fit(
            [FRANCAIS, FRANCAIS + " article"], ["éditorial", "autre"]
        )
        pages = pd.DataFrame([page("https://x.fr/a", FRANCAIS), page("https://y.com/b", ANGLAIS),
                              page("https://x.fr/regle/contact", FRANCAIS)])
        resultat = classer({"en": self.modele, "fr": francais}, pages)
        self.assertEqual(list(resultat["modele"]), ["fr", "en", ""])  # la règle ne route pas
        self.assertEqual(list(resultat["source"]), ["modèle", "modèle", "règle"])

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
            with mock.patch.object(cli, "MODELE", modele), \
                    mock.patch.object(cli, "MODELE_FR", Path(dossier, "absent.joblib")), \
                    contextlib.redirect_stdout(io.StringIO()):
                for _ in range(2):  # relancer ne duplique pas les colonnes
                    self.assertEqual(cli.main(["predire", "--contenu", str(contenu)]), 0)
            apres = cli._lire(contenu)
        self.assertEqual(list(apres.columns), [*avant.columns, *cli.COLONNES])
        pd.testing.assert_frame_equal(apres[avant.columns], avant, check_dtype=False)
        self.assertEqual(list(apres["type_de_page"]), ["produit", NON_CLASSEE, ""])
        self.assertEqual(list(apres["type_source"]), ["règle", "", ""])


class TestTypeDeclareParLeSitemap(unittest.TestCase):
    """Étape 004 : le nom du sitemap d'origine déclare le type ; `etiqueter` ne le voit jamais."""

    def setUp(self):
        corpus = pd.DataFrame(
            [page("https://x.fr", f"ajouter panier livraison taille {i}") for i in range(5)]
            + [page("https://x.fr", f"auteur publié lecture article {i}") for i in range(5)]
        )
        self.modele = _pipeline().set_params(tfidf__min_df=1).fit(
            textes(corpus), ["produit"] * 5 + ["éditorial"] * 5
        )

    def test_noms_de_sitemap(self):  # test 1
        d = "https://x.fr/"
        attendu = {
            "product_cat-sitemap.xml": "catégorie", "product_cat-sitemap2.xml": "catégorie",
            "product_cat_sitemap.xml": "catégorie", "product_cat.xml": "catégorie",
            "sitemap_collections_1.xml": "catégorie",
            "product-sitemap.xml": "produit", "product-sitemap3.xml": "produit",
            "wp-sitemap-posts-product-1.xml": "produit", "sitemap_products_2.xml": "produit",
            "post-sitemap.xml": "éditorial", "post-sitemap2.xml": "éditorial",
            "wp-sitemap-posts-post-1.xml": "éditorial", "sitemap_blogs_1.xml": "éditorial",
            "product_tag-sitemap.xml": None, "category-sitemap.xml": None,
            "page-sitemap.xml": None, "sitemap.xml": None, "sitemap_pages_1.xml": None,
            "sitemap_products.xml": None,
        }
        for nom, type_page in attendu.items():
            self.assertEqual(type_declare(d + nom), type_page, nom)
        # paramètres ignorés, chemin ignoré, casse ignorée
        self.assertEqual(type_declare(d + "sitemap_products_1.xml?from=1&to=2"), "produit")
        self.assertEqual(type_declare(d + "a/b/Product-Sitemap.xml"), "produit")
        for vide in ("", None, "liens de la page de départ", "page de départ"):
            self.assertIsNone(type_declare(vide))

    def classer(self, url, sitemap, texte="panier taille"):
        pages = pd.DataFrame([page(url, texte, sitemap_origine=sitemap)])
        resultat = classer(self.modele, pages)
        return resultat["type"].iloc[0], resultat["source"].iloc[0]

    def test_fiche_sous_shop_issue_d_un_sitemap_produit(self):  # test 2
        self.assertEqual(self.classer("https://x.fr/shop/x/savon/", "https://x.fr/product-sitemap.xml"),
                         ("produit", "sitemap"))
        self.assertEqual(self.classer("https://x.fr/boutique/savon-rose-100g/", "https://x.fr/product-sitemap2.xml"),
                         ("produit", "sitemap"))
        # même adresse sans type déclaré : l'ancienne règle « shop = catégorie » s'applique
        self.assertEqual(self.classer("https://x.fr/shop/x/savon/", "https://x.fr/page-sitemap.xml"),
                         ("catégorie", "règle"))

    def test_index_de_dossier_connu_reste_aux_regles(self):  # test 3
        self.assertEqual(self.classer("https://x.fr/shop/", "https://x.fr/product-sitemap.xml"),
                         ("catégorie", "règle"))
        self.assertEqual(self.classer("https://x.fr/blog/", "https://x.fr/product-sitemap.xml"),
                         ("catégorie", "règle"))

    def test_accueil_et_autre_restent_aux_regles(self):  # test 4
        sitemap = "https://x.fr/product-sitemap.xml"
        self.assertEqual(self.classer("https://x.fr/panier", sitemap), ("autre", "règle"))
        self.assertEqual(self.classer("https://x.fr/", sitemap), ("accueil", "règle"))
        self.assertEqual(self.classer("https://x.fr/contact", "https://x.fr/post-sitemap.xml"), ("autre", "règle"))

    def test_sans_la_colonne_resultats_identiques(self):  # test 5
        urls = ["https://x.fr/", "https://x.fr/shop/a/b/", "https://x.fr/shop/", "https://x.fr/blog/a",
                "https://x.fr/panier", "https://x.fr/a", "https://x.fr/services/a"]
        sans = pd.DataFrame([page(u, "panier taille") for u in urls])
        attendu = [etiqueter(p) or predire(self.modele, pd.DataFrame([p]))["type"].iloc[0]
                   for p in sans.to_dict("records")]
        resultat = classer(self.modele, sans)
        self.assertEqual(list(resultat["type"]), attendu)
        self.assertNotIn("sitemap", set(resultat["source"]))
        for vide in ("", "https://x.fr/sitemap.xml", "liens de la page de départ"):  # colonne sans type déclaré
            avec = sans.assign(sitemap_origine=vide)
            pd.testing.assert_frame_equal(classer(self.modele, avec), resultat)

    def test_etiqueter_ne_voit_jamais_le_sitemap(self):  # test 6
        self.assertNotIn("sitemap", open(regles.__file__, encoding="utf-8").read().lower())
        p = page("https://x.fr/shop/x/savon/")
        self.assertEqual(etiqueter({**p, "sitemap_origine": "https://x.fr/product-sitemap.xml"}), etiqueter(p))
        self.assertEqual(etiqueter(p), "catégorie")  # l'étiquette d'entraînement ne change pas

    def test_predire_joint_l_inventaire_sans_ajouter_la_colonne(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            contenu, modele = racine / "contenu_x.csv", racine / "m.joblib"
            avant = pd.DataFrame([page("https://x.fr/shop/a/savon/", "ajouter panier"),
                                  page("https://x.fr/shop/", "ajouter panier"),
                                  page("https://x.fr/b", "auteur publié", mots="")])
            avant.to_csv(contenu, index=False)
            pd.DataFrame({"url": avant["url"], "sitemap_origine": ["https://x.fr/product-sitemap.xml"] * 3}
                         ).to_csv(racine / "inventaire_x.csv", index=False)
            joblib.dump({"modele": self.modele, "sklearn": sklearn.__version__}, modele)
            with mock.patch.object(cli, "MODELE", modele), \
                    mock.patch.object(cli, "MODELE_FR", racine / "absent.joblib"), \
                    contextlib.redirect_stdout(io.StringIO()) as sortie:
                self.assertEqual(cli.main(["predire", "--contenu", str(contenu)]), 0)
            apres = cli._lire(contenu)
            self.assertEqual(list(apres.columns), [*avant.columns, *cli.COLONNES])  # pas de sitemap_origine
            self.assertEqual(list(apres["type_source"]), ["sitemap", "règle", ""])
            self.assertEqual(list(apres["type_de_page"]), ["produit", "catégorie", ""])
            self.assertIn("Pages décidées par le sitemap : 1 / 2", sortie.getvalue())
            contenu_seul = racine / "sous" / "contenu_y.csv"  # sans inventaire : comportement actuel
            contenu_seul.parent.mkdir()
            avant.to_csv(contenu_seul, index=False)
            joblib.dump({"modele": self.modele, "sklearn": sklearn.__version__}, modele)
            with mock.patch.object(cli, "MODELE", modele), \
                    mock.patch.object(cli, "MODELE_FR", racine / "absent.joblib"), \
                    contextlib.redirect_stdout(io.StringIO()) as sortie:
                self.assertEqual(cli.main(["predire", "--contenu", str(contenu_seul)]), 0)
            self.assertIn("absents", sortie.getvalue())
            self.assertEqual(list(cli._lire(contenu_seul)["type_source"]), ["règle", "règle", ""])


def fiche(url, type_page, source, sitemap=""):
    return {"url": url, "type_de_page": type_page, "type_source": source, "sitemap_origine": sitemap}


class TestFamilles(unittest.TestCase):
    """Étape 005 : quatre familles sans le modèle ; une page que rien de sûr ne classe est indéterminée."""
    SANS_CMS = {"prestashop": False}
    PRESTASHOP = {"prestashop": True}

    def test_une_page_par_ligne_du_tableau_dans_l_ordre_des_priorites(self):  # test 1
        cas = [
            # 1. le type déclaré par le sitemap, même sous /blog/
            (fiche("https://x.fr/shop/a/savon/", "produit", "sitemap"), ("produit", "sitemap")),
            (fiche("https://x.fr/blog/a", "catégorie", "sitemap"), ("catégorie", "sitemap")),
            # 2. /blog ou /blogs, ou category-sitemap : éditorial, même si une règle dit autre chose
            (fiche("https://x.fr/blog/x", "autre", "règle"), ("éditorial", "structure")),
            (fiche("https://x.fr/fr/blogs/news/x", "produit", "modèle"), ("éditorial", "structure")),
            (fiche("https://x.fr/a", "produit", "modèle", "https://x.fr/category-sitemap.xml"), ("éditorial", "structure")),
            # 3. la règle : trois types gardés, service, autre et accueil réunis en information
            (fiche("https://x.fr/p/a", "produit", "règle"), ("produit", "règle")),
            (fiche("https://x.fr/c/a", "catégorie", "règle"), ("catégorie", "règle")),
            (fiche("https://x.fr/n/a", "éditorial", "règle"), ("éditorial", "règle")),
            (fiche("https://x.fr/contact", "autre", "règle"), ("information", "règle")),
            (fiche("https://x.fr/services/a", "service", "règle"), ("information", "règle")),
            (fiche("https://x.fr/", "accueil", "règle"), ("information", "règle")),
            (fiche("https://x.fr/pages/a", "autre", "règle"), ("information", "règle")),  # règle avant structure
            # 4. structure : information
            (fiche("https://x.fr/a", "produit", "modèle", "https://x.fr/page-sitemap.xml"), ("information", "structure")),
            (fiche("https://x.fr/a", "produit", "modèle", "https://x.fr/wp-sitemap-posts-page-1.xml"), ("information", "structure")),
            (fiche("https://x.fr/a", "produit", "modèle", "https://x.fr/sitemap_pages_1.xml"), ("information", "structure")),
            (fiche("https://x.fr/pages/a-propos", "produit", "modèle"), ("information", "structure")),
            (fiche("https://x.fr/policies/privacy", "catégorie", "modèle"), ("information", "structure")),
            (fiche("https://x.fr/search", "catégorie", "modèle"), ("information", "structure")),
            (fiche("https://x.fr/content/3-conditions-generales", "produit", "modèle"), ("information", "structure")),
            # 6. suffixes PowerBoutique
            (fiche("https://x.fr/savon-noir-c2x123", "autre", "modèle"), ("produit", "structure")),
            (fiche("https://x.fr/savons-c102x45", "autre", "modèle"), ("catégorie", "structure")),
            (fiche("https://x.fr/conseils-c1200x7", "autre", "modèle"), ("éditorial", "structure")),
            # 7. rien de sûr
            (fiche("https://x.fr/a", "produit", "modèle"), ("indéterminée", "")),
        ]
        for page, attendu in cas:
            self.assertEqual(famille(page, self.SANS_CMS), attendu, page)
        self.assertEqual(famille(fiche("https://x.fr/12-coffrets", "produit", "modèle"), self.PRESTASHOP),
                         ("catégorie", "structure"))  # 5.

    def test_adresse_prestashop_seulement_sur_un_site_prestashop(self):  # test 2
        livraison = fiche("https://x.fr/1-livraison", "produit", "modèle")
        pretashop = [f"https://x.fr/cat/{i}-nom.html" for i in range(20)]
        self.assertEqual(famille(livraison, contexte_site(pretashop)), ("catégorie", "structure"))
        self.assertEqual(famille(livraison, contexte_site(pretashop[:19])), ("indéterminée", ""))
        self.assertEqual(famille(livraison, contexte_site(["https://x.fr/", "https://x.fr/1-livraison"])),
                         ("indéterminée", ""))  # argasol : /1-livraison existe sans site PrestaShop
        self.assertTrue(contexte_site([f"https://x.fr/fr/cat/{i}-nom.html" for i in range(20)])["prestashop"])
        self.assertFalse(contexte_site([f"https://x.fr/a/b/{i}-nom.html" for i in range(30)])["prestashop"])
        # sur un site PrestaShop : pas de dossier supplémentaire, pas de .html
        contexte = contexte_site(pretashop)
        for url in ("https://x.fr/cat/12-coffrets", "https://x.fr/12-coffrets.html", "https://x.fr/coffrets"):
            self.assertEqual(famille(fiche(url, "produit", "modèle"), contexte), ("indéterminée", ""), url)

    def test_page_du_modele_sans_structure_est_indeterminee(self):  # test 3
        for type_page in ("produit", "catégorie", "éditorial", "autre", "service"):
            self.assertEqual(famille(fiche("https://x.fr/une-page", type_page, "modèle"), self.SANS_CMS),
                             ("indéterminée", ""))
        self.assertEqual(famille(fiche("https://x.fr/une-page", "non classée", ""), self.SANS_CMS), ("indéterminée", ""))

    def test_types_inchanges_par_la_commande_familles(self):  # test 4
        corpus = pd.DataFrame(
            [page("https://x.fr", f"ajouter panier livraison taille {i}") for i in range(5)]
            + [page("https://x.fr", f"auteur publié lecture article {i}") for i in range(5)]
        )
        modele = _pipeline().set_params(tfidf__min_df=1).fit(textes(corpus), ["produit"] * 5 + ["éditorial"] * 5)
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            contenu, joblib_ = racine / "contenu_x.csv", racine / "m.joblib"
            urls = ["https://x.fr/", "https://x.fr/blog/a", "https://x.fr/contact", "https://x.fr/shop/a/b/",
                    "https://x.fr/une-page", "https://x.fr/erreur"]
            pd.DataFrame([page(u, "ajouter panier") for u in urls[:5]] + [page(urls[5], "", mots="")]
                         ).to_csv(contenu, index=False)
            pd.DataFrame({"url": urls, "sitemap_origine": ["x"] * 3 + ["https://x.fr/product-sitemap.xml"] + ["x"] * 2}
                         ).to_csv(racine / "inventaire_x.csv", index=False)
            joblib.dump({"modele": modele, "sklearn": sklearn.__version__}, joblib_)
            with mock.patch.object(cli, "MODELE", joblib_), \
                    mock.patch.object(cli, "MODELE_FR", racine / "absent.joblib"), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["predire", "--contenu", str(contenu)]), 0)
                avant = cli._lire(contenu)
                self.assertEqual(cli.main(["familles", "--contenu", str(contenu)]), 0)
                apres = cli._lire(contenu)
                self.assertEqual(cli.main(["familles", "--contenu", str(contenu)]), 0)  # relancer ne duplique pas
                self.assertEqual(list(cli._lire(contenu).columns), list(apres.columns))
                self.assertEqual(cli.main(["predire", "--contenu", str(contenu)]), 0)  # predire retire les familles
                self.assertEqual(list(cli._lire(contenu).columns), list(avant.columns))
        self.assertEqual(list(apres.columns), [*avant.columns, "famille", "famille_source", "plateforme", "gabarit"])
        pd.testing.assert_frame_equal(apres[avant.columns], avant)  # type_de_page et type_* inchangés
        self.assertEqual(list(apres["famille"]), ["information", "éditorial", "information", "produit", "indéterminée", ""])
        self.assertEqual(list(apres["famille_source"]), ["règle", "structure", "règle", "sitemap", "", ""])

    def test_sitemaps_wordpress_sans_extension_seo(self):  # test 5
        d = "https://x.fr/"
        self.assertEqual(type_declare(d + "wp-sitemap-taxonomies-product_cat-1.xml"), "catégorie")
        self.assertEqual(type_declare(d + "wp-sitemap-posts-product-2.xml"), "produit")
        self.assertEqual(type_declare(d + "wp-sitemap-posts-post-1.xml"), "éditorial")
        self.assertEqual(structure_declaree(d + "wp-sitemap-posts-page-1.xml"), "information")
        self.assertEqual(structure_declaree(d + "category-sitemap.xml"), "éditorial")
        self.assertEqual(structure_declaree(d + "page-sitemap2.xml"), "information")
        for nom in ("product_tag-sitemap.xml", "sitemap.xml", "wp-sitemap-taxonomies-category-1.xml"):
            self.assertIsNone(type_declare(d + nom))
            self.assertIsNone(structure_declaree(d + nom))
        self.assertIsNone(type_declare(d + "category-sitemap.xml"))  # pas un type de page


class TestRouteurDeLangue(unittest.TestCase):
    def router(self, textes, sites, modeles=("en", "fr")):
        return langue.router(pd.Series(textes), pd.Series(sites), set(modeles))

    def test_texte_francais_vers_le_modele_francais(self):
        r = self.router([FRANCAIS], ["x.fr"]).iloc[0]
        self.assertEqual((r["langue"], r["modele"], r["repli"]), ("fr", "fr", ""))

    def test_texte_anglais_vers_le_modele_anglais(self):
        r = self.router([ANGLAIS], ["y.com"]).iloc[0]
        self.assertEqual((r["langue"], r["modele"], r["repli"]), ("en", "en", ""))

    def test_texte_court_prend_la_langue_majoritaire_du_site(self):
        r = self.router([FRANCAIS, FRANCAIS, ANGLAIS, "Panier"], ["x.fr"] * 4)
        self.assertEqual(tuple(r.iloc[3]), ("fr", "fr", langue.REPLI_TEXTE_COURT))

    def test_texte_court_sur_un_site_sans_texte_long_va_a_l_anglais(self):
        r = self.router(["Panier", "Connexion"], ["x.fr", "x.fr"]).iloc[0]
        self.assertEqual(tuple(r), ("en", "en", langue.REPLI_SITE_SANS_TEXTE))

    def test_langue_sans_modele_va_a_l_anglais(self):
        allemand = ("Unser Kaffee wird jede Woche in kleinen Mengen von Hand geröstet und noch am "
                    "selben Tag verschickt, damit er frisch bei Ihnen ankommt. In dieser Anleitung "
                    "erklären wir, wie Sie Ihre Espressomühle zu Hause richtig einstellen.")
        r = self.router([allemand], ["z.de"]).iloc[0]
        self.assertEqual(tuple(r), ("de", "en", langue.REPLI_SANS_MODELE))

    def test_meme_texte_meme_langue(self):
        self.assertEqual({langue.detecter(FRANCAIS) for _ in range(5)}, {"fr"})


class TestEntrainementFrancais(unittest.TestCase):
    def test_cli_entraine_et_predire_route(self):
        lignes = [page(f"https://a.fr/actu-{i}", f"{FRANCAIS} actualité {i}", lot="entrainement",
                       etiquette="éditorial") for i in range(6)]
        lignes += [page(f"https://a.fr/compte-{i}", f"{FRANCAIS} connexion compte mot de passe {i}",
                        lot="entrainement", etiquette="autre") for i in range(6)]
        lignes += [page("https://a.fr/actu-test", f"{FRANCAIS} actualité test", lot="test réservé",
                        etiquette="éditorial"),
                   page("https://a.fr/dup", f"{FRANCAIS} actualité test", lot="entrainement",
                        etiquette="éditorial")]  # même texte que le test : écartée
        with tempfile.TemporaryDirectory() as dossier:
            corpus, sortie = Path(dossier, "corpus_fr.csv"), Path(dossier, "fr.joblib")
            pd.DataFrame(lignes).to_csv(corpus, index=False)
            reglages = {**cli.REGLAGES_FR, "tfidf__min_df": 1}  # mini-corpus : mots rares
            with mock.patch.object(cli, "REGLAGES_FR", reglages), \
                    contextlib.redirect_stdout(io.StringIO()) as sortie_texte:
                code = cli.main(["entrainer", "--langue", "fr", "--corpus", str(corpus),
                                 "--sortie", str(sortie)])
            self.assertEqual(code, 0)
            self.assertIn("Entraînement : 12 pages", sortie_texte.getvalue())
            self.assertIn("texte en double ou présent dans le test : 1", sortie_texte.getvalue())
            francais = joblib.load(sortie)["modele"]

            anglais = _pipeline().set_params(tfidf__min_df=1).fit(
                [ANGLAIS, ANGLAIS + " shop"], ["éditorial", "catégorie"]
            )
            en = Path(dossier, "en.joblib")
            joblib.dump({"modele": anglais, "sklearn": sklearn.__version__}, en)
            contenu = Path(dossier, "contenu_a.fr.csv")
            pd.DataFrame([page("https://a.fr/x", FRANCAIS), page("https://a.fr/y", "Panier")]).to_csv(
                contenu, index=False
            )
            with mock.patch.object(cli, "MODELE", en), mock.patch.object(cli, "MODELE_FR", sortie), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["predire", "--contenu", str(contenu)]), 0)
            apres = cli._lire(contenu)
        self.assertEqual(list(apres["type_modele"]), ["fr", "fr"])
        self.assertEqual(list(apres["type_langue_repli"]), ["", langue.REPLI_TEXTE_COURT])
        self.assertTrue(set(apres["type_de_page"]) <= {"éditorial", "autre"})


if __name__ == "__main__":
    unittest.main()
