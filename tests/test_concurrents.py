"""Orchestration vérifiée sur des sites locaux : l'un répond, un autre bloque (HTTP 403 ou page
anti-robot en HTTP 200), deux sites ouverts sont collectés en parallèle."""

import contextlib
import csv
import io
import logging
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import joblib
import pandas as pd
import sklearn

from src.collecte import client as client_http
from src.collecte import echantillon
from src.collecte.client import ECHEC_LOCAL, ClientPoli
from src.collecte.decouverte import decouvrir
from src.concurrents.__main__ import lire_resultats, main, statut_echec
from src.modeles import __main__ as etape_4
from src.modeles.classifieur import _pipeline, textes


DEFI = b"<html><head><title>Just a moment...</title></head><body></body></html>"


def servir(test, bloque, journal=None, hote="127.0.0.1", routes=None, demandes=None):
    """`bloque` : False, True (HTTP 403) ou "anti-robot" (page de vérification en HTTP 200).

    `routes` : chemin -> (statut, corps) qui l'emporte sur la réponse par défaut ; `demandes`
    reçoit le chemin de chaque requête.
    """
    class Site(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            self.send_error(403)

        def do_GET(self):
            if journal is not None:
                journal.append(time.monotonic())
            if demandes is not None:
                demandes.append(self.path)
            if routes is not None and self.path in routes:
                statut, corps = routes[self.path]
                self.send_response(statut)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                if statut == 200:
                    self.wfile.write(corps)
                return
            existe = self.path in ("/", "/a", "/b", "/c")
            statut = 403 if bloque is True else 200 if existe else 404
            liens = "".join(f'<a href="/{c}">{c}</a>' for c in "abc")
            corps = f"<title>t</title><h1>Savon</h1><p>savon noir {self.path[1:]}</p>{liens}{test.suffixe}".encode()
            if bloque == "anti-robot":
                corps = DEFI
            self.send_response(statut)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            if statut == 200:
                self.wfile.write(corps)

        def log_message(self, *args):
            pass

    serveur = ThreadingHTTPServer((hote, 0), Site)
    test.addCleanup(serveur.server_close)
    test.addCleanup(serveur.shutdown)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return f"{hote}:{serveur.server_port}"


class TestConcurrents(unittest.TestCase):
    suffixe = ""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        minimum = mock.patch.object(client_http, "DELAI_MIN", 0)  # serveurs locaux : pas d'attente
        minimum.start()
        self.addCleanup(minimum.stop)
        temporaire = tempfile.TemporaryDirectory()
        self.addCleanup(temporaire.cleanup)
        self.dossier = Path(temporaire.name)

    def resultats(self, *lignes):
        chemin = self.dossier / "resultats_x.csv"
        with chemin.open("w", encoding="utf-8", newline="") as fichier:
            csv.writer(fichier).writerows([["position", "source", "site", "cercle"], *lignes])
        return chemin

    def test_ordre_des_cercles(self):
        sites = lire_resultats(self.resultats(
            [1, "google", "grand.com", "généraliste"], [2, "google", "a.fr", "niche"],
            [3, "google", "fr.wikipedia.org", "généraliste"], [4, "bing", "m.youtube.com", "niche"],
            [5, "bing", "blog.fr", "hors cercle"], [6, "brave", "b.fr", "niche"],
        ))
        self.assertEqual([(s["site"], s["ecart"]) for s in sites], [
            ("a.fr", ""), ("b.fr", ""), ("grand.com", ""), ("blog.fr", "écarté : hors cercle"),
            ("fr.wikipedia.org", "écarté : plateforme"), ("m.youtube.com", "écarté : plateforme"),
        ])

    def test_statut_distingue_site_et_reseau_local(self):
        self.assertEqual(statut_echec("page non lue — https://x.fr/ : HTTP 403"), "bloqué par le site")
        self.assertEqual(statut_echec(f"robots.txt injoignable ({ECHEC_LOCAL})"), "échec local")
        self.assertEqual(statut_echec("https://x.fr/ : interdit par robots.txt"), "interdit par robots.txt")
        self.assertEqual(statut_echec("https://x.fr/sitemap.xml : HTTP 404"), "non collecté")

    def test_refus_du_proxy_local_de_bout_en_bout(self):
        proxy = servir(self, True)  # répond 403 à CONNECT, comme un proxy d'entreprise
        environnement = {"HTTPS_PROXY": f"http://{proxy}", "https_proxy": f"http://{proxy}"}
        with mock.patch.dict("os.environ", environnement):
            decouverte = decouvrir("https://exemple.invalid/", ClientPoli(0))
        self.assertEqual(statut_echec(" ; ".join(decouverte.avertissements)), "échec local")

    def test_un_blocage_n_arrete_pas_la_collecte(self):
        bloque, ouvert = servir(self, True), servir(self, False)
        corpus = pd.DataFrame({"titre": ["a", "b"], "meta_description": "", "texte": ["savon", "noir"]})
        modele = _pipeline().set_params(tfidf__min_df=1).fit(textes(corpus), ["produit", "autre"])
        joblib.dump({"modele": modele, "sklearn": sklearn.__version__}, self.dossier / "m.joblib")
        fichier = self.resultats([1, "google", bloque, "niche"], [2, "bing", ouvert, "niche"])
        with (mock.patch.object(etape_4, "MODELE", self.dossier / "m.joblib"),
              contextlib.redirect_stdout(io.StringIO())):
            main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"),
                  "--delai", "0", "--schema", "http", "--par-section", "3"])
        with (self.dossier / "c" / "bilan.csv").open(encoding="utf-8") as f:
            premier, second = csv.DictReader(f)
        self.assertEqual((premier["statut"], premier["pages_analysees"]), ("bloqué par le site", "0"))
        self.assertIn("HTTP 403", premier["remarque"])
        self.assertEqual(second["statut"], "collecté")
        self.assertEqual(
            (second["pages_listees"], second["pages_retenues"], second["pages_analysees"]), ("4", "4", "4")
        )
        self.assertEqual(second["mots_median"], "7")  # H1 1 + savon noir 2 + lettre 1 + liens 3
        nom = ouvert.replace(":", "_")
        self.assertEqual(
            {p.name for p in (self.dossier / "c" / nom).iterdir()},
            {f"inventaire_{nom}.csv", f"contenu_{nom}.csv", f"mots_cles_{nom}.csv", f"mots_cles_{nom}.md",
             f"sections_{nom}.csv", f"langues_{nom}.csv", f"html_{nom}.csv", "html", "conflits_plateforme.csv"},
        )
        with (self.dossier / "c" / nom / f"inventaire_{nom}.csv").open(encoding="utf-8") as f:
            inventaire = list(csv.reader(f))
        self.assertEqual(inventaire[0], ["url", "section", "statut_http", "sitemap_origine"])
        self.assertEqual(sorted(l[3] for l in inventaire[1:]),
                         ["liens de la page de départ"] * 3 + ["page de départ"])
        with (self.dossier / "c" / nom / f"sections_{nom}.csv").open(encoding="utf-8") as f:
            self.assertEqual(list(csv.reader(f))[1:], [["/", "4", "4"]])  # 4 URLs ≤ 1 000 : site entier

        # Reprise d'un seul site, avec une page plus longue que la limite par défaut de csv.
        self.suffixe = "<p>" + "mot " * 40000 + "</p>"
        # Seuil abaissé sous 4 URLs : même code d'échantillonnage que pour le client.
        with (mock.patch.object(etape_4, "MODELE", self.dossier / "m.joblib"),
              mock.patch.object(echantillon, "SEUIL_ENTIER", 3),
              contextlib.redirect_stdout(io.StringIO())):
            main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"), "--delai", "0",
                  "--schema", "http", "--par-section", "1", "--sites", ouvert])
        with (self.dossier / "c" / nom / f"sections_{nom}.csv").open(encoding="utf-8") as f:
            self.assertEqual(list(csv.reader(f))[1:], [["/", "4", "1"]])
        with (self.dossier / "c" / "bilan.csv").open(encoding="utf-8") as f:
            garde, repris = csv.DictReader(f)
        self.assertEqual(garde, premier)
        self.assertEqual((repris["statut"], repris["pages_analysees"]), ("collecté", "1"))
        self.assertGreater(int(repris["mots_median"]), 40000)

    def modele(self):
        corpus = pd.DataFrame({"titre": ["a", "b"], "meta_description": "", "texte": ["savon", "noir"]})
        modele = _pipeline().set_params(tfidf__min_df=1).fit(textes(corpus), ["produit", "autre"])
        joblib.dump({"modele": modele, "sklearn": sklearn.__version__}, self.dossier / "m.joblib")
        return mock.patch.object(etape_4, "MODELE", self.dossier / "m.joblib")

    def test_page_anti_robot_en_200_site_bloque(self):
        defi, ouvert = servir(self, "anti-robot"), servir(self, False)
        fichier = self.resultats([1, "google", defi, "niche"], [2, "bing", ouvert, "niche"])
        with self.modele(), contextlib.redirect_stdout(io.StringIO()):
            main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"),
                  "--delai", "0", "--schema", "http"])
        with (self.dossier / "c" / "bilan.csv").open(encoding="utf-8") as f:
            premier, second = csv.DictReader(f)
        self.assertEqual((premier["statut"], premier["pages_analysees"]), ("bloqué par le site", "0"))
        self.assertIn("vérification anti-robot", premier["remarque"])
        self.assertFalse((self.dossier / "c" / defi.replace(":", "_") / f"mots_cles_{defi.replace(':', '_')}.csv").exists())
        self.assertEqual(second["statut"], "collecté")

    def test_sites_collectes_en_parallele(self):
        temps_a, temps_b = [], []
        # Deux domaines distincts pour la cadence : 127.0.0.1 et 127.0.0.2.
        site_a = servir(self, False, temps_a)
        site_b = servir(self, False, temps_b, "127.0.0.2")
        fichier = self.resultats([1, "google", site_a, "niche"], [2, "bing", site_b, "niche"])
        with self.modele(), contextlib.redirect_stdout(io.StringIO()):
            main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"),
                  "--delai", "0.2", "--schema", "http", "--paralleles", "2"])
        # Chaque site garde son délai entre deux requêtes...
        for temps in (temps_a, temps_b):
            self.assertGreaterEqual(min(b - a for a, b in zip(temps, temps[1:])), 0.19)
        # ... et les deux sites avancent en même temps, pas l'un après l'autre.
        self.assertLess(min(temps_b), max(temps_a))
        self.assertLess(min(temps_a), max(temps_b))
        tous = sorted(temps_a + temps_b)
        self.assertLess(min(b - a for a, b in zip(tous, tous[1:])), 0.19)  # domaines différents : pas d'attente mutuelle
        with (self.dossier / "c" / "bilan.csv").open(encoding="utf-8") as f:
            self.assertEqual([l["statut"] for l in csv.DictReader(f)], ["collecté", "collecté"])

    def lancer_bilan(self, *lignes, options=()):
        fichier = self.resultats(*lignes)
        with (self.modele(), mock.patch("src.collecte.client.time.sleep"),
              contextlib.redirect_stdout(io.StringIO())):
            main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"),
                  "--delai", "0", "--schema", "http", *options])
        with (self.dossier / "c" / "bilan.csv").open(encoding="utf-8") as f:
            return {l["site"]: l for l in csv.DictReader(f)}

    def test_site_coupe_ou_sitemap_non_lu_partiel_jamais_collecte(self):  # test 11
        coupe = servir(self, False, routes={"/b": (429, b"")})  # 429 persistant : le site est arrêté
        routes = {}
        sitemap_en_panne = servir(self, False, routes=routes)
        routes["/robots.txt"] = (200, f"User-agent: *\nSitemap: http://{sitemap_en_panne}/sm.xml".encode())
        routes["/sm.xml"] = (500, b"")  # sitemap déclaré, non lu : l'inventaire est incomplet
        usuel_absent = servir(self, False)  # /sitemap.xml et adresses usuelles en 404, non déclarées
        bilan = self.lancer_bilan([1, "google", coupe, "niche"], [2, "bing", sitemap_en_panne, "niche"],
                                  [3, "brave", usuel_absent, "niche"])
        self.assertEqual(bilan[coupe]["statut"], "partiel")
        self.assertEqual(bilan[coupe]["pages_analysees"], "1")  # l'accueil, déjà lu à la découverte
        self.assertIn("2 page(s) non visitée(s)", bilan[coupe]["remarque"])  # /a et /c ; /b est la page en 429
        self.assertIn("non visitée (arrêt : 429 persistant)", bilan[coupe]["remarque"])
        self.assertEqual(bilan[sitemap_en_panne]["statut"], "partiel")  # toutes ses pages sont analysées
        self.assertEqual(bilan[sitemap_en_panne]["pages_analysees"], "4")
        self.assertIn("sitemap non lu", bilan[sitemap_en_panne]["remarque"])
        self.assertIn("HTTP 500", bilan[sitemap_en_panne]["remarque"])
        self.assertEqual(bilan[usuel_absent]["statut"], "collecté")  # un 404 usuel ne compte pas
        self.assertEqual(bilan[usuel_absent]["pages_analysees"], "4")
        # Mots-clés et types sont calculés quand même sur un site partiel.
        nom = coupe.replace(":", "_")
        contenu = self.dossier / "c" / nom / f"contenu_{nom}.csv"
        self.assertTrue((contenu.parent / f"mots_cles_{nom}.csv").exists())
        self.assertIn("type_de_page", contenu.read_text(encoding="utf-8").splitlines()[0])

    def test_bilan_compte_les_reponses_429_du_site(self):
        coupe = servir(self, False, routes={"/b": (429, b"")})  # 1 requête + 3 relances, toutes en 429
        bilan = self.lancer_bilan([1, "google", coupe, "niche"])
        self.assertEqual(bilan[coupe]["reponses_429"], "4")
        calme = servir(self, False)
        self.assertEqual(self.lancer_bilan([1, "google", calme, "niche"])[calme]["reponses_429"], "0")

    def test_avec_client_meme_code_meme_execution(self):  # test 12
        client, concurrent = servir(self, False), servir(self, False)
        lignes = [[1, "google", concurrent, "niche"], [2, "bing", client, "site client"]]
        sans = self.lancer_bilan(*lignes)
        self.assertEqual(sans[client]["statut"], "écarté : site client")  # sans l'option : écarté
        self.assertFalse((self.dossier / "c" / client.replace(":", "_")).exists())
        avec = self.lancer_bilan(*lignes, options=["--avec-client"])
        self.assertEqual((avec[client]["statut"], avec[client]["cercle"]), ("collecté", "site client"))
        self.assertEqual((avec[concurrent]["statut"], avec[concurrent]["cercle"]), ("collecté", "niche"))
        nom = client.replace(":", "_")
        dossier = self.dossier / "c" / nom
        self.assertEqual(avec[client]["pages_analysees"], avec[concurrent]["pages_analysees"])
        self.assertTrue({f"contenu_{nom}.csv", f"inventaire_{nom}.csv", f"html_{nom}.csv"}
                        <= {f.name for f in dossier.iterdir()})  # mêmes fichiers que les concurrents

    def test_plan_sans_collecte(self):  # test 13
        demandes_a, demandes_b = [], []
        site_a = servir(self, False, demandes=demandes_a)
        site_b = servir(self, False, hote="127.0.0.2", demandes=demandes_b)
        fichier = self.resultats([1, "google", site_a, "niche"], [2, "bing", site_b, "niche"])
        sortie = io.StringIO()
        with mock.patch("src.collecte.client.time.sleep"), contextlib.redirect_stdout(sortie):
            code = main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"),
                         "--delai", "2", "--schema", "http", "--plan"])
        self.assertEqual(code, 0)
        for demandes in (demandes_a, demandes_b):  # robots.txt, adresses de sitemap, page de départ
            self.assertEqual(sorted(set(demandes)), ["/", "/robots.txt", "/sitemap.xml",
                                                     "/sitemap_index.xml", "/wp-sitemap.xml"])
            self.assertEqual(demandes.count("/"), 1)  # aucune page de contenu au-delà de l'accueil
        dossier = self.dossier / "c"
        self.assertEqual([f.name for f in dossier.iterdir()], ["plan.csv"])  # ni bilan, ni contenu
        with (dossier / "plan.csv").open(encoding="utf-8") as f:
            lignes = list(csv.DictReader(f))
        self.assertEqual([l["site"] for l in lignes], [site_a, site_b])
        self.assertEqual({l["urls_listees"] for l in lignes}, {"4"})
        self.assertEqual({l["pages_prevues"] for l in lignes}, {"4"})  # 4 ≤ 1 000 : site entier
        self.assertEqual({l["sitemaps"] for l in lignes}, {"3"})  # trois adresses usuelles, 404
        self.assertEqual({l["duree_min_s"] for l in lignes}, {"14.0"})  # (3 + 4) × 2 s
        self.assertEqual({l["sitemaps_non_lus"] for l in lignes}, {"0"})
        self.assertIn("Total : 8 pages prévues sur 2 site(s)", sortie.getvalue())

    def test_plan_signale_le_sitemap_non_lu(self):  # test 11 (--plan)
        routes = {}
        site = servir(self, False, routes=routes)
        routes["/robots.txt"] = (200, f"User-agent: *\nSitemap: http://{site}/sm.xml".encode())
        routes["/sm.xml"] = (503, b"")
        fichier = self.resultats([1, "google", site, "niche"])
        sortie = io.StringIO()
        with mock.patch("src.collecte.client.time.sleep"), contextlib.redirect_stdout(sortie):
            main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"),
                  "--delai", "0", "--schema", "http", "--plan"])
        self.assertIn("1 sitemap(s) non lu(s) : le site serait « partiel »", sortie.getvalue())


if __name__ == "__main__":
    unittest.main()
