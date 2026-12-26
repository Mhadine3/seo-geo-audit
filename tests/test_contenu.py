"""Contenu vérifié sur deux pages HTML fixes, puis collecte contre un serveur local."""

import contextlib
import csv
import io
import logging
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from src.collecte import client as client_http
from src.collecte import pages as cli
from src.collecte.contenu import analyser, blocs_gabarit, blocs_repetes, compteurs
from src.collecte.signaux import ACHAT, APPEL_ACTION, AVIS, LIVRAISON, PRIX, RETOURS

PAGES = Path(__file__).parent / "pages"


def html(nom):
    return (PAGES / nom).read_bytes()


class TestPagesFixes(unittest.TestCase):
    maxDiff = None

    def test_page_produit(self):
        self.assertEqual(compteurs(analyser(html("produit.html"))), {
            "titre": "Savon à l'argan | Boutique Test",
            "meta_description": "Savon artisanal à l'huile d'argan.",
            "h1_nombre": 1, "h1": "Savon à l'argan",
            "h2_nombre": 2, "h2": "Livraison et retours | Composition",
            "mots_code": 0, "mots": 37,  # par bloc : 3 + 6 + 5 + 4 + 3 + 3 + 4 + 5 + 1 + 3
            "prix": "oui", "montants_nombre": 2, "avis": "oui",
            "cta_nombre": 1, "cta": "Ajouter au panier",
            "livraison": "oui", "retours": "oui",
            "offre_principale": "oui", "offres_meme_niveau": 0, "offres_nombre": 1,
            "texte": "Savon à l'argan | Un savon doux, fabriqué à Lyon. | 12,90 € au lieu de 15€ | "
                     "4,8/5 (27 avis) | Ajouter au panier | Livraison et retours | Livraison en 48 h | "
                     "Retours gratuits sous 30 jours | Composition | Huile d'argan, eau.",
        })

    def test_page_article_sans_signal_commercial(self):
        resultat = compteurs(analyser(html("article.html")))
        texte = resultat.pop("texte")
        self.assertEqual(resultat, {
            "titre": "Choisir son savon", "meta_description": "",
            "h1_nombre": 1, "h1": "Choisir son savon", "h2_nombre": 1, "h2": "Script de calcul",
            "mots": 35, "mots_code": 3, "prix": "non", "montants_nombre": 0, "avis": "non",
            "cta_nombre": 0, "cta": "", "livraison": "non", "retours": "non",
            "offre_principale": "non", "offres_meme_niveau": 0, "offres_nombre": 0,  # « $20 » est du code
        })
        self.assertTrue(texte.startswith("Choisir son savon | Par la rédaction | À notre avis"))
        self.assertNotIn("Accueil", texte)
        self.assertNotIn("Livraison", texte)
        self.assertNotIn("echo", texte)

    def test_code_en_ligne_ne_soude_pas_les_mots(self):
        resultat = compteurs(analyser("<p>valeur <code>null</code> acceptée</p><pre><code>a b</code></pre>"))
        self.assertEqual(resultat["texte"], "valeur | acceptée")
        self.assertEqual((resultat["mots"], resultat["mots_code"]), (2, 3))

    def test_donnees_structurees_seules(self):
        page = analyser(
            '<script type="application/ld+json">{"@graph": [{"offers": {"price": 10}}]}</script>'
            '<script type="application/ld+json">{invalide</script><p>Bonjour</p>'
        )
        resultat = compteurs(page)
        self.assertEqual((resultat["prix"], resultat["montants_nombre"]), ("oui", 0))
        self.assertEqual(resultat["avis"], "non")


class TestSignaux(unittest.TestCase):
    def test_motifs(self):
        cas = [
            (PRIX, ["12 €", "1 299,00 €", "29€90", "$1,299.99", "£5", "20 euros", "300 MAD",
                    "3,00 €", "3,00€", "€ 3,00", "€3,00", "4.50 EUR", "4.50EUR", "€\u00a012,50"],
             ["5 M€", "$2 million", "$HOME", "12 mois", "€", "€ 5 M"]),
            (ACHAT, ["Ajouter au panier", "Acheter", "J'achète", "Add to cart", "Buy now"],
             ["Achat sécurisé", "Paiement", "En savoir plus"]),
            (AVIS, ["27 avis", "1,204 reviews", "4.8 out of 5", "★★★★☆", "Avis clients"],
             ["à notre avis", "code reviews", "le 4/5/2026"]),
            (LIVRAISON, ["Livraison offerte", "Free shipping", "livré en 48 h"],
             ["livraison continue", "continuous delivery"]),
            (RETOURS, ["Retours gratuits", "30-day returns", "Satisfait ou remboursé"],
             ["retour à l'accueil", "returns a value", "retour d'expérience"]),
            (APPEL_ACTION, ["Ajouter au panier", "J'achète", "Prendre rendez-vous", "Get started"],
             ["Mentions légales", "Getting started", "Bookmarks"]),
        ]
        for motif, positifs, negatifs in cas:
            for texte in positifs:
                self.assertTrue(motif.search(texte), texte)
            for texte in negatifs:
                self.assertFalse(motif.search(texte), texte)


class TestPrixEntiers(unittest.TestCase):
    def test_le_montant_entier_est_reconnu(self):
        for texte, montant in [("Prix : € 3,00 TTC", "€ 3,00"), ("le lot 4.50 EUR", "4.50 EUR"),
                               ("soit 3,00€ pièce", "3,00€"), ("4.50EUR", "4.50EUR")]:
            self.assertEqual(PRIX.search(texte).group(0), montant)


def _vignette(nom, prix, bouton=""):
    return (f'<li><div class="vignette"><a href="/p/{nom}">{nom.title()}</a>'
            f'<span>{prix}</span>{bouton}</div></li>')


class TestOffres(unittest.TestCase):
    def test_fiche_avec_suggestions_une_offre_principale(self):
        suggestions = "".join(_vignette(n, f"{i},00 €") for i, n in enumerate(["a", "b", "c", "d"], 3))
        page = analyser(
            '<main><div class="fiche"><h1>Savon argan</h1><p>Prix : € 8,50</p>'
            '<form><button>Ajouter au panier</button></form></div>'
            f'<section><h2>Vous aimerez aussi</h2><ul>{suggestions}</ul></section></main>'
        )
        self.assertEqual((page.offre_principale, page.offres_meme_niveau, page.offres_nombre),
                         (True, 4, 5))

    def test_h1_du_produit_apres_un_h1_de_menu(self):
        page = analyser(
            '<div id="mobile-menu-header"><h1>Menu</h1></div>'
            '<div class="offre"><h1>Doudoune légère</h1><p>229,00 €</p>'
            '<form><button>Add to cart</button></form></div>'
        )
        self.assertEqual((page.offre_principale, page.h1), (True, ["Menu", "Doudoune légère"]))

    def test_encarts_associes_retires_du_texte_et_des_boutons(self):
        suggestions = "".join(
            _vignette(n, "3,00 €", "<button>Ajouter au panier</button>") for n in ["lait anesse", "lait chevre"]
        )
        resultat = compteurs(analyser(
            '<main><div class="fiche"><h1>Savon argan</h1><p>5,00 €</p>'
            '<button>Ajouter au panier</button></div>'
            f'<section><h2>Vous aimerez aussi</h2><ul>{suggestions}</ul></section></main>'
        ))
        self.assertEqual(resultat["texte"], "Savon argan | 5,00 € | Ajouter au panier | Vous aimerez aussi")
        self.assertEqual((resultat["cta_nombre"], resultat["cta"]), (1, "Ajouter au panier"))
        self.assertEqual((resultat["offre_principale"], resultat["offres_nombre"]), ("oui", 3))

    def test_grille_les_vignettes_restent_le_contenu(self):
        tuiles = "".join(_vignette(n, "3,00 €", "<button>Acheter</button>") for n in ("argan", "coco"))
        resultat = compteurs(analyser(f"<main><h1>Savons</h1><ul>{tuiles}</ul></main>"))
        for nom in ("Argan", "Coco"):
            self.assertIn(nom, resultat["texte"])
        self.assertEqual(resultat["cta_nombre"], 2)

    def test_grille_plusieurs_offres_au_meme_niveau(self):
        tuiles = "".join(_vignette(n, "4.50 EUR", "<button>Acheter</button>") for n in "abc")
        page = analyser(f"<main><h1>Savons</h1><ul>{tuiles}</ul></main>")
        self.assertEqual((page.offre_principale, page.offres_meme_niveau, page.offres_nombre),
                         (False, 3, 3))

    def test_vignettes_sans_bouton_comptees_comme_offres(self):
        tuiles = "".join(_vignette(n, "3,00 €") for n in "abcde")
        page = analyser(f"<main><h1>Gamme argan</h1><ul>{tuiles}</ul></main>")
        self.assertEqual((page.offre_principale, page.offres_meme_niveau), (False, 5))

    def test_bouton_hors_du_bloc_du_h1_pas_d_offre_principale(self):
        page = analyser(
            "<main><h1>Nos savons</h1><p>Un savon pour chaque peau.</p>"
            f"<ul>{_vignette('a', '5 €', '<button>Acheter</button>')}</ul></main>"
        )
        self.assertEqual((page.offre_principale, page.offres_meme_niveau), (False, 1))

    def test_montants_sans_offre(self):
        page = analyser("<main><h1>Tarifs</h1><p>Livraison 4,90 €</p><p>Express 9,90 €</p></main>")
        self.assertEqual((page.offre_principale, page.offres_nombre), (False, 0))


class TestPiedEtNavigation(unittest.TestCase):
    def test_pied_et_menus_sans_balise_semantique_retires(self):
        resultat = compteurs(analyser(
            '<div id="maincontainer"><div class="site-nav"><a href="/">Boutique</a></div>'
            '<h1>Savon</h1><p>Un savon doux.</p>'
            '<div class="card"><p>Vignette</p><div class="card-footer">Voir la fiche</div></div>'
            '<ol class="breadcrumb"><li>Accueil</li></ol>'
            '<div id="footercontainer"><p>Livraison gratuite dès 45 €</p>'
            '<p>Retours gratuits</p><p>4,8/5 (27 avis)</p></div></div>'
        ))
        self.assertEqual(resultat["texte"], "Savon | Un savon doux. | Vignette | Voir la fiche")
        self.assertEqual((resultat["livraison"], resultat["retours"], resultat["avis"]),
                         ("non", "non", "non"))

    def test_classes_de_la_page_entiere_ignorees(self):
        resultat = compteurs(analyser(
            '<body class="navbar-is-fixed-top footer-sticky-1"><main class="footer-top-hidden">'
            '<h2>Programme</h2><div id="main-nav-products-content"><p>Aide au logement.</p></div>'
            '</main></body>'
        ))
        self.assertEqual(resultat["texte"], "Programme | Aide au logement.")

    def test_bandeau_repete_retire_du_texte_et_des_signaux(self):
        bandeau = "<div><p>Livraison gratuite dès 45 €</p><p>Retours gratuits sous 30 jours</p></div>"
        pages = [analyser(f"<h1>Savon {i}</h1>{bandeau}") for i in range(4)]
        pages += [analyser(f"<h1>Article {i}</h1><p>Texte</p>") for i in range(3)]
        pages.append(analyser("<h1>Livraison</h1><p>Livraison en 48 h partout en France.</p>"))
        gabarit = blocs_gabarit(pages)
        self.assertEqual(gabarit, {"livraison gratuite dès 45 €", "retours gratuits sous 30 jours"})
        fiche = compteurs(pages[0], gabarit=gabarit)
        self.assertEqual(fiche["texte"], "Savon 0")
        self.assertEqual((fiche["livraison"], fiche["retours"]), ("non", "non"))
        self.assertEqual(compteurs(pages[-1], gabarit=gabarit)["livraison"], "oui")
        self.assertEqual(blocs_gabarit(pages[:4]), frozenset())  # trop peu de pages


class TestBoutonAchat(unittest.TestCase):
    def test_bouton_d_achat_garde_meme_present_sur_toutes_les_pages(self):
        fiches = [
            ("/savons/", analyser(f"<div>Nous contacter</div><h1>Savon {i}</h1><p>{i},00 €</p>"
                                  "<a href='/contact'>Nous contacter</a><button>Ajouter au panier</button>"))
            for i in range(6)
        ]
        repetes = blocs_repetes(fiches)
        self.assertIn("ajouter au panier", repetes)  # répété : mais c'est le vrai bouton
        resultat = compteurs(fiches[0][1], repetes)
        self.assertEqual((resultat["cta_nombre"], resultat["cta"]), (1, "Ajouter au panier"))


class TestRepetition(unittest.TestCase):
    def test_retire_le_commun_du_site_pas_celui_d_une_section(self):
        def page(corps):
            return analyser(f"<div>Menu maison</div><p>{corps}</p>")

        produits = [("/p/", page(f"Livraison offerte</p><p>Produit {i}")) for i in range(9)]
        repetes = blocs_repetes([*produits, ("/blog/", page("Article"))])
        self.assertEqual(repetes, {"menu maison"})
        self.assertEqual(
            compteurs(produits[0][1], repetes)["texte"], "Livraison offerte | Produit 0"
        )

    def test_trop_peu_de_pages(self):
        self.assertEqual(blocs_repetes([("/", analyser("<p>a</p>"))] * 4), frozenset())


class TestCollectePages(unittest.TestCase):
    def setUp(self):
        self.requetes = requetes = []
        self.statuts = statuts = {"/panne": 500, "/absente": 404, "/ancienne": 301, "/a/": 301, "/b/": 301, "/dehors": 301}

        cibles = {
            "/ancienne": "/produit", "/a/": "/a", "/b/": "/a", "/dehors": "https://ailleurs.example/",
        }

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                requetes.append(self.path)
                corps, type_contenu = b"", "text/html; charset=utf-8"
                if self.path == "/robots.txt":
                    corps, type_contenu = b"User-agent: *\nDisallow: /prive", "text/plain"
                elif self.path == "/doc":
                    corps, type_contenu = b"%PDF", "application/pdf"
                elif self.path == "/latin":
                    corps, type_contenu = "<p>été</p>".encode("latin-1"), "text/html; charset=iso-8859-1"
                elif self.path not in statuts:
                    corps = html("produit.html")
                self.send_response(statuts.get(self.path, 200))
                if self.path in cibles:
                    self.send_header("Location", cibles[self.path])
                self.send_header("Content-Type", type_contenu)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def log_message(self, *args):
                pass

        serveur = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.addCleanup(serveur.server_close)
        self.addCleanup(serveur.shutdown)
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{serveur.server_port}"
        minimum = mock.patch.object(client_http, "DELAI_MIN", 0)  # serveur local : pas d'attente
        minimum.start()
        self.addCleanup(minimum.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def lancer(self, *entrees):
        with tempfile.TemporaryDirectory() as dossier:
            inventaire, sortie = Path(dossier, "inventaire_x.csv"), Path(dossier, "contenu.csv")
            with inventaire.open("w", encoding="utf-8", newline="") as fichier:
                csv.writer(fichier).writerows([
                    ["url", "section", "statut_http"],
                    *([self.base + chemin, "/", statut] for chemin, statut in entrees),
                ])
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["--inventaire", str(inventaire), "--delai", "0", "--sortie", str(sortie)])
            with sortie.open(encoding="utf-8", newline="") as fichier:
                return {l["url"].removeprefix(self.base): l for l in csv.DictReader(fichier)}

    def test_une_ligne_par_page_et_erreurs_sans_crash(self):
        lignes = self.lancer(
            ("/produit", "200"), ("/panne", ""), ("/absente", ""), ("/ancienne", ""),
            ("/doc", ""), ("/prive/x", ""), ("/latin", ""), ("/connue-404", "404"),
        )
        self.assertEqual(
            {chemin: (l["statut_http"], l["erreur"]) for chemin, l in lignes.items()},
            {
                "/produit": ("200", ""),
                "/panne": ("500", "HTTP 500"),
                "/absente": ("404", "HTTP 404"),
                "/ancienne": ("301", f"redirige vers une page déjà listée : {self.base}/produit"),
                "/doc": ("200", "pas du HTML (application/pdf)"),
                "/prive/x": ("", "interdit par robots.txt"),
                "/latin": ("200", ""),
                "/connue-404": ("404", "HTTP 404 (étape 1)"),
            },
        )
        self.assertEqual(lignes["/produit"]["montants_nombre"], "2")
        self.assertEqual(lignes["/panne"]["mots"], "")  # vide, jamais 0 : non mesuré
        self.assertEqual(lignes["/latin"]["texte"], "été")
        self.assertNotIn("/prive/x", self.requetes)
        self.assertNotIn("/connue-404", self.requetes)

    def test_redirection_interne_suivie_une_seule_fois(self):
        lignes = self.lancer(("/a/", "301"), ("/b/", ""), ("/dehors", ""))
        self.assertEqual(
            [(l["statut_http"], l["url_finale"], l["mots"]) for l in lignes.values()],
            [("200", f"{self.base}/a", "37"), ("301", "", ""), ("301", "", "")],
        )
        self.assertIn("déjà listée", lignes["/b/"]["erreur"])
        self.assertIn("hors du site", lignes["/dehors"]["erreur"])

    def test_analyse_en_echec_n_arrete_pas(self):
        with mock.patch.object(cli, "analyser", side_effect=RecursionError):
            lignes = self.lancer(("/produit", ""), ("/latin", ""))
        self.assertEqual(
            {l["erreur"] for l in lignes.values()}, {"analyse impossible (RecursionError)"}
        )

    def test_arret_apres_refus_repetes(self):
        chemins = [f"/r{i}" for i in range(8)]
        self.statuts.update(dict.fromkeys(chemins, 403))
        lignes = self.lancer(*((c, "") for c in chemins))
        self.assertEqual(len(lignes), 8)
        # Cinq refus de suite, puis arrêt : 5 pages demandées, dans l'ordre de visite réparti
        # (et non plus les 5 premières de l'inventaire), les 3 autres jamais demandées.
        self.assertEqual(self.requetes[0], "/robots.txt")
        self.assertEqual(len(self.requetes), 1 + 5)
        self.assertTrue(set(self.requetes[1:]) <= set(chemins))
        self.assertEqual(self.requetes[1:], ["/r0", "/r4", "/r2", "/r6", "/r1"])


if __name__ == "__main__":
    unittest.main()
