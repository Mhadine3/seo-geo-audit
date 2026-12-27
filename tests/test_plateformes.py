"""Profils de plateforme (architecture 009, phase A) : reconnaissance, gabarit, décision, conflits.

Toutes les pages sont inventées ici : aucun test ne dépend de `data/` ni de pages collectées.
"""

import contextlib
import csv
import gzip
import io
import re
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.collecte.archive import nom_de_fichier
from src.modeles import __main__ as cli
from src.modeles.familles import contexte_site, famille
from src.modeles.sitemaps import structure_declaree, type_declare
from src.plateformes.profils import INCONNUE, dossiers_editorial, dossiers_information, profils, suffixes_adresse
from src.plateformes.reconnaissance import ArchiveSite, classes_body, gabarit, plateforme_du_site, reconnaitre

SIGNATURES = {
    "shopify": '<script src="https://cdn.shopify.com/s/files/theme.js"></script>',
    "woocommerce": '<link href="/wp-content/plugins/woocommerce/assets/css/w.css"><script src="/wp-content/themes/x.js">',
    "prestashop": "<script>var prestashop = {cart: {}};</script>",
    "oxatis": '<meta name="generator" content="Oxatis (www.oxatis.com)">',
    "wordpress": '<link href="/wp-content/themes/x/style.css"><script src="/wp-includes/js/jquery.js"></script>',
}
MOTS_ISOLES = '<script src="/modules/x/y.js"></script><link href="/themes/classic/a.css"><div id="ps_cart"></div>'


def html(signature="", classe="", corps="texte"):
    return f'<html><head>{signature}</head><body class="{classe}">{corps}</body></html>'


def pages(signature, n, total=6, autre=MOTS_ISOLES):
    return [html(signature if i < n else autre) for i in range(total)]


class TestReconnaissance(unittest.TestCase):
    def test_chaque_plateforme_est_reconnue_par_sa_signature_propre(self):
        for nom, signature in SIGNATURES.items():
            self.assertEqual(reconnaitre(pages(signature, 6)), nom, nom)
        self.assertEqual(set(profils()), set(SIGNATURES))

    def test_des_mots_isoles_ne_suffisent_pas(self):
        self.assertEqual(reconnaitre(pages(MOTS_ISOLES, 6)), INCONNUE)
        self.assertEqual(reconnaitre([html("themes/x/assets/a.css") for _ in range(6)]), INCONNUE)
        self.assertEqual(reconnaitre([]), INCONNUE)

    def test_au_moins_la_moitie_des_pages_lues(self):
        self.assertEqual(reconnaitre(pages(SIGNATURES["shopify"], 3)), "shopify")  # 3 sur 6 : limite exacte
        self.assertEqual(reconnaitre(pages(SIGNATURES["shopify"], 2)), INCONNUE)  # 2 sur 6
        self.assertEqual(reconnaitre(pages(SIGNATURES["shopify"], 2, total=4)), "shopify")  # 2 sur 4

    def test_woocommerce_l_emporte_sur_wordpress_mais_pas_deux_autres(self):
        self.assertEqual(reconnaitre(pages(SIGNATURES["woocommerce"] + SIGNATURES["wordpress"], 6)), "woocommerce")
        self.assertEqual(reconnaitre(pages(SIGNATURES["wordpress"], 6)), "wordpress")
        deux = [html(SIGNATURES["shopify"] + SIGNATURES["prestashop"]) for _ in range(6)]
        self.assertEqual(reconnaitre(deux), INCONNUE)  # deux plateformes au niveau : jamais devinée

    def test_balise_generator_dans_les_deux_ordres_d_attributs(self):
        a = '<meta content="Oxatis (www.oxatis.com)" name="generator">'
        self.assertEqual(reconnaitre([html(a) for _ in range(2)]), "oxatis")


class TestGabarit(unittest.TestCase):
    def lire(self, plateforme, classe, url="https://x.fr/p"):
        return gabarit(plateforme, url, html(classe=classe))

    def test_classes_de_body_de_chaque_plateforme(self):
        cas = [
            ("shopify", "template-product x", "produit"), ("shopify", "template-collection", "catégorie"),
            ("shopify", "template-article", "éditorial"), ("shopify", "template-page", "information"),
            ("woocommerce", "single single-product product-template-default", "produit"),
            ("woocommerce", "archive tax-product_cat woocommerce-page", "catégorie"),
            ("woocommerce", "post-type-archive post-type-archive-product woocommerce-shop", "catégorie"),
            ("woocommerce", "single single-post", "éditorial"), ("woocommerce", "page page-template-default", "information"),
            ("prestashop", "page-product product-id-1", "produit"), ("prestashop", "page-category", "catégorie"),
            ("prestashop", "page-cms", "information"), ("prestashop", "ybc_blog", "éditorial"),
            ("wordpress", "single-post", "éditorial"), ("wordpress", "page", "information"),
        ]
        for plateforme, classe, attendu in cas:
            self.assertEqual(self.lire(plateforme, classe)[1], attendu, (plateforme, classe))

    def test_pieges_connus(self):
        # l'accueil WooCommerce contient des produits mais n'est pas une catégorie : « home » avant « page »
        self.assertEqual(self.lire("woocommerce", "home page page-template-default woocommerce-page"),
                         ("home", "information", "faible"))
        # « woocommerce-page » seul (compte, panier) ne dit ni produit ni catégorie
        self.assertEqual(self.lire("woocommerce", "woocommerce-page woocommerce-cart"), ("", "", ""))
        # une marque PrestaShop n'a pas de gabarit : elle reste aux règles
        self.assertEqual(self.lire("prestashop", "page-manufacturer"), ("", "", ""))
        # aucune classe, aucune plateforme, aucun HTML
        self.assertEqual(gabarit("woocommerce", "https://x.fr/", None), ("", "", ""))
        self.assertEqual(gabarit(INCONNUE, "https://x.fr/", html(classe="single-product")), ("", "", ""))
        self.assertEqual(classes_body("<html><body>sans classe</body></html>"), ())
        self.assertEqual(classes_body("<BODY\n id='a'\n class='Un  DEUX'>"), ("un", "deux"))

    def test_oxatis_lit_le_suffixe_de_l_adresse_le_plus_long_d_abord(self):
        for fin, attendu in (("-c2x12", "produit"), ("-c102x7", "catégorie"), ("-c1200x3", "éditorial")):
            self.assertEqual(gabarit("oxatis", f"https://x.fr/dossier/mon-nom{fin}", None)[1], attendu)
        self.assertEqual(gabarit("oxatis", "https://x.fr/dossier/mon-nom-c2x12", None)[0], "-c2x")
        self.assertEqual(gabarit("oxatis", "https://x.fr/dossier/mon-nom", None), ("", "", ""))


class TestDecision(unittest.TestCase):
    def page(self, **autres):
        return {"url": "https://x.fr/une-page", "type_de_page": "produit", "type_source": "sitemap",
                "sitemap_origine": "", **autres}

    def test_le_gabarit_decide_en_premier_quand_la_plateforme_est_reconnue(self):
        p = self.page(gabarit_famille="catégorie", gabarit_force="fort")
        self.assertEqual(famille(p, {"prestashop": False, "plateforme": "shopify"}), ("catégorie", "gabarit"))
        # même page, plateforme inconnue : l'ordre d'avant, sans aucun changement
        self.assertEqual(famille(p, {"prestashop": False, "plateforme": INCONNUE}), ("produit", "sitemap"))
        self.assertEqual(famille(p, {"prestashop": False}), ("produit", "sitemap"))
        # plateforme reconnue mais gabarit inconnu : l'ordre d'avant
        self.assertEqual(famille(self.page(gabarit_famille="", gabarit_force=""), {"plateforme": "shopify"}), ("produit", "sitemap"))

    def test_page_de_selection_la_famille_vient_des_regles_pas_du_gabarit_faible(self):
        # page statique WooCommerce qui présente des produits : classe « page » seule, aucune classe de catégorie
        p = self.page(url="https://x.fr/fetedesmeres/", type_de_page="catégorie", type_source="règle",
                      gabarit_famille="information", gabarit_force="faible")
        self.assertEqual(famille(p, {"prestashop": False, "plateforme": "woocommerce"}), ("catégorie", "règle"))

    def test_index_de_blog_wordpress_classe_page_seule_vient_du_dossier_blog(self):
        # comme louiseemoi.com/blog/ : classe « page » seule, le dossier « blog » de l'adresse décide (structure)
        p = self.page(url="https://x.fr/blog/", type_de_page="autre", type_source="règle",
                      gabarit_famille="information", gabarit_force="faible")
        self.assertEqual(famille(p, {"prestashop": False, "plateforme": "woocommerce"}), ("éditorial", "structure"))
        # et si la page porte la classe forte de blog, elle décide dès le premier rang
        fort = self.page(url="https://x.fr/journal/", type_de_page="autre", type_source="règle",
                         gabarit_famille="éditorial", gabarit_force="fort")
        self.assertEqual(famille(fort, {"prestashop": False, "plateforme": "wordpress"}), ("éditorial", "gabarit"))

    def test_page_que_rien_d_autre_ne_decide_le_gabarit_faible_s_applique_en_dernier(self):
        p = self.page(url="https://x.fr/livraison/", type_de_page="autre", type_source="modèle",  # ni sitemap ni règle
                      gabarit_famille="information", gabarit_force="faible")
        self.assertEqual(famille(p, {"prestashop": False, "plateforme": "woocommerce"}), ("information", "gabarit"))
        # plateforme inconnue : le gabarit faible n'existe pas, la page reste indéterminée
        self.assertEqual(famille(p, {"prestashop": False, "plateforme": INCONNUE}), ("indéterminée", ""))

    def test_la_force_de_chaque_gabarit_des_profils(self):
        faibles = {"page", "home", "page-cms", "page-index", "template-page", "template-index"}
        for nom, profil in profils().items():
            for classe, _, force in profil.classes_body:
                self.assertEqual(force, "faible" if classe in faibles else "fort", (nom, classe))
        # contact, plan du site, recherche, panier disent ce que la page contient : forts
        for classe in ("page-contact", "page-sitemap", "template-search", "template-cart"):
            forces = {f for pr in profils().values() for c, _, f in pr.classes_body if c == classe}
            self.assertEqual(forces, {"fort"}, classe)

    def test_une_classe_forte_l_emporte_sur_une_classe_faible_de_la_meme_page(self):
        self.assertEqual(gabarit("woocommerce", "https://x.fr/p", html(classe="page tax-product_cat"))[1:], ("catégorie", "fort"))
        self.assertEqual(gabarit("prestashop", "https://x.fr/p", html(classe="page-cms page-contact"))[1:], ("information", "fort"))

    def test_un_gabarit_sans_force_est_refuse(self):
        from src.plateformes import profils as module
        with tempfile.TemporaryDirectory() as dossier:
            f = Path(dossier) / "x.toml"
            f.write_text('nom = "x"\n[gabarits]\nbody = [{ classe = "a", famille = "produit" }]\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                module._lire(f)

    def test_motifs_deplaces_dans_les_profils_donnent_les_memes_resultats_qu_avant(self):
        ancien_motifs = (
            ("catégorie", re.compile(r"product_cat[-_.].*|sitemap_collections_\d+\.xml|wp-sitemap-taxonomies-product_cat-\d+\.xml")),
            ("produit", re.compile(r"product-sitemap\d*\.xml|wp-sitemap-posts-product-\d+\.xml|sitemap_products_\d+\.xml")),
            ("éditorial", re.compile(r"post-sitemap\d*\.xml|wp-sitemap-posts-post-\d+\.xml|sitemap_blogs_\d+\.xml")),
        )
        ancien_structures = (
            ("éditorial", re.compile(r"category-sitemap\d*\.xml")),
            ("information", re.compile(r"page-sitemap\d*\.xml|wp-sitemap-posts-page-\d+\.xml|sitemap_pages_\d+\.xml")),
        )
        noms = ["product_cat-sitemap.xml", "product_cat.xml", "sitemap_collections_1.xml", "wp-sitemap-taxonomies-product_cat-2.xml",
                "product-sitemap.xml", "product-sitemap3.xml", "wp-sitemap-posts-product-1.xml", "sitemap_products_9.xml",
                "post-sitemap.xml", "wp-sitemap-posts-post-1.xml", "sitemap_blogs_1.xml", "category-sitemap.xml",
                "page-sitemap2.xml", "wp-sitemap-posts-page-1.xml", "sitemap_pages_1.xml", "product_tag-sitemap.xml",
                "sitemap.xml", "wp-sitemap-taxonomies-category-1.xml", "sitemap_products_1.xml?from=1", "x-product-sitemap.xml", ""]
        for nom in noms:
            url = "https://x.fr/" + nom
            attendu_type = next((t for t, m in ancien_motifs if m.fullmatch(nom.split("?")[0].lower())), None)
            attendu_structure = next((t for t, m in ancien_structures if m.fullmatch(nom.split("?")[0].lower())), None)
            self.assertEqual(type_declare(url), attendu_type, nom)
            self.assertEqual(structure_declaree(url), attendu_structure, nom)
        self.assertEqual(dossiers_information(), {"pages", "policies", "search"})
        self.assertEqual(dossiers_editorial(), {"blog", "blogs"})
        self.assertEqual([f for _, f, _ in suffixes_adresse()], ["éditorial", "catégorie", "produit"])  # le plus long d'abord
        self.assertTrue(contexte_site([f"https://x.fr/a/{i}-b.html" for i in range(20)])["prestashop"])
        self.assertFalse(contexte_site([f"https://x.fr/a/{i}-b.html" for i in range(19)])["prestashop"])


COLONNES = ["url", "mots", "texte", "type_de_page", "type_source"]
PAGES_WOO = [  # url, classe de body, type donné par ailleurs, sitemap d'origine
    ("https://w.fr/", "home page page-template-default", ("accueil", "règle"), ""),
    ("https://w.fr/shop/", "archive post-type-archive-product woocommerce-page", ("autre", "règle"), "https://w.fr/page-sitemap.xml"),
    ("https://w.fr/produit/a/", "single single-product", ("éditorial", "règle"), ""),
    ("https://w.fr/categorie/b/", "archive tax-product_cat", ("catégorie", "règle"), ""),
    ("https://w.fr/a-propos/", "page page-template-default", ("autre", "règle"), ""),
    ("https://w.fr/journal/x/", "single single-post", ("éditorial", "règle"), ""),
]


def fabriquer_site(racine: Path, signature: str | None, archive: bool = True) -> Path:
    """Un site de 6 pages : contenu, inventaire et (si `archive`) HTML archivé, comme la collecte les écrit."""
    contenu = racine / "contenu_w.csv"
    pd.DataFrame([[u, "100", "t", t[0], t[1]] for u, _, t, _ in PAGES_WOO], columns=COLONNES).to_csv(contenu, index=False)
    pd.DataFrame({"url": [p[0] for p in PAGES_WOO], "sitemap_origine": [p[3] for p in PAGES_WOO]}
                 ).to_csv(racine / "inventaire_w.csv", index=False)
    if archive:
        (racine / "html").mkdir()
        with (racine / "html_w.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["url", "url_finale", "statut_http", "erreur", "fichier", "encodage", "collecte_le"])
            for url, classe, _, _ in PAGES_WOO:
                nom = nom_de_fichier(url)
                with gzip.open(racine / "html" / nom, "wb") as g:
                    g.write(html(signature or "", classe).encode("utf-8"))
                w.writerow([url, url, "200", "", nom, "", "2026-12-27T10:00:00+00:00"])
    return contenu


def lancer_familles(contenu: Path) -> pd.DataFrame:
    with contextlib.redirect_stdout(io.StringIO()):
        assert cli.main(["familles", "--contenu", str(contenu)]) == 0
    return cli._lire(contenu)


class TestCommandeFamilles(unittest.TestCase):
    def test_site_reconnu_gabarit_decide_conflit_liste(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            contenu = fabriquer_site(racine, SIGNATURES["woocommerce"])
            r = lancer_familles(contenu)
            self.assertEqual(list(r["plateforme"]), ["woocommerce"] * 6)
            self.assertEqual(list(r["gabarit"]), ["home", "post-type-archive-product", "single-product", "tax-product_cat", "page", "single-post"])
            self.assertEqual(list(r["famille"]), ["information", "catégorie", "produit", "catégorie", "information", "éditorial"])
            # l'accueil et « à propos » (classes faibles) sont décidés par les règles, avant le gabarit faible
            self.assertEqual(list(r["famille_source"]), ["règle", "gabarit", "gabarit", "gabarit", "règle", "gabarit"])
            conflits = pd.read_csv(racine / "conflits_plateforme.csv")
            self.assertEqual(list(conflits.columns), ["url", "plateforme", "gabarit", "famille_gabarit", "famille_sitemap"])
            self.assertEqual(conflits.to_dict("records"), [{
                "url": "https://w.fr/shop/", "plateforme": "woocommerce", "gabarit": "post-type-archive-product",
                "famille_gabarit": "catégorie", "famille_sitemap": "information"}])

    def test_plateforme_inconnue_donne_exactement_les_memes_familles_qu_avant(self):
        resultats = {}
        for nom, signature, archive in (("sans archive", None, False), ("mots isoles", MOTS_ISOLES, True)):
            with tempfile.TemporaryDirectory() as dossier:
                racine = Path(dossier)
                r = lancer_familles(fabriquer_site(racine, signature, archive))
                self.assertEqual(set(r["plateforme"]), {"inconnue"}, nom)
                self.assertEqual(set(r["gabarit"].fillna("")), {""}, nom)
                self.assertEqual(len(pd.read_csv(racine / "conflits_plateforme.csv")), 0, nom)
                resultats[nom] = (list(r["famille"]), list(r["famille_source"]))
        self.assertEqual(resultats["sans archive"], resultats["mots isoles"])
        # et ce sont les familles d'avant les profils, calculées par les règles seules
        contexte = contexte_site([p[0] for p in PAGES_WOO])
        avant = [famille({"url": u, "type_de_page": t[0], "type_source": t[1], "sitemap_origine": s}, contexte)
                 for u, _, t, s in PAGES_WOO]
        self.assertEqual(resultats["sans archive"], ([a for a, _ in avant], [b for _, b in avant]))
        self.assertEqual(resultats["sans archive"][0], ["information", "information", "éditorial", "catégorie", "information", "éditorial"])

    def test_archive_lue_depuis_le_dossier_du_contenu(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            fabriquer_site(racine, SIGNATURES["shopify"])
            archive = ArchiveSite(racine, "w")
            self.assertEqual(plateforme_du_site(archive), "shopify")
            self.assertEqual(len(archive.echantillon()), 6)  # l'accueil et 5 pages
            self.assertEqual(archive.echantillon()[0], "https://w.fr/")
            self.assertFalse(ArchiveSite(racine, "absent"))


if __name__ == "__main__":
    unittest.main()
