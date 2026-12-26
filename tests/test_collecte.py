"""Collecte testée de bout en bout contre un mini-site servi en local (aucun accès Internet)."""

import contextlib
import csv
import gzip
import io
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from src.collecte import client as client_http
from src.collecte.__main__ import main
from src.collecte.client import ClientPoli
from src.collecte.pages import delai_valide
from src.collecte.decouverte import sections
from src.collecte.robots import Robots


class TestRobots(unittest.TestCase):
    def test_jokers_priorite_et_groupes(self):
        robots = Robots(
            "User-agent: autre\nDisallow: /\n\n"
            "User-agent: *\nDisallow: /panier\nDisallow: /*?tri=\nDisallow: /*.pdf$\n"
            "Allow: /panier/aide\nCrawl-delay: 3\n",
            "seo-geo-audit",
        )
        attendu = {
            "/": True, "/panier/1": False, "/panier/aide": True, "/p?tri=prix": False,
            "/p?page=2": True, "/doc.pdf": False, "/doc.pdf.html": True,
        }
        for chemin, autorise in attendu.items():
            self.assertEqual(robots.autorise("https://x.fr" + chemin), autorise, chemin)
        self.assertEqual(robots.crawl_delay, 3)

    def test_groupe_specifique_prioritaire(self):
        texte = "User-agent: *\nDisallow:\n\nUser-agent: SEO-GEO-audit\nDisallow: /\n"
        self.assertFalse(Robots(texte, "seo-geo-audit").autorise("https://x.fr/"))
        self.assertTrue(Robots(texte, "autre").autorise("https://x.fr/"))


class TestSections(unittest.TestCase):
    def test_sections(self):
        base = "https://x.fr"
        attendu = {
            "/": "/", "/contact": "/", "/blog": "/blog/", "/blog/a": "/blog/",
            "/fr": "/fr/", "/fr/blog/a": "/fr/blog/",
        }
        self.assertEqual(
            sections(base + c for c in attendu), {base + c: s for c, s in attendu.items()}
        )


class TestDelaiMinimum(unittest.TestCase):
    def test_jamais_sous_une_seconde(self):
        self.assertEqual(ClientPoli(0).delai, 1.0)
        self.assertEqual(ClientPoli(0.2).delai, 1.0)
        self.assertEqual(ClientPoli(3).delai, 3)
        self.assertEqual(delai_valide("1"), 1.0)
        with self.assertRaises(Exception):
            delai_valide("0.5")


class TestCadenceParDomaine(unittest.TestCase):
    """Sans réseau : la session HTTP est simulée, on relève les attentes demandées."""

    def test_attente_par_domaine(self):
        client = ClientPoli(delai=1.0)
        client._robots = {o: __import__("src.collecte.robots", fromlist=["Robots"]).Robots("", "x")
                          for o in ("https://a.example", "https://www.a.example", "https://b.example")}
        reponse = mock.MagicMock(status_code=200, headers={})
        attentes = []
        with (mock.patch.object(client._session, "request", return_value=reponse),
              mock.patch("src.collecte.client.time.sleep", side_effect=attentes.append)):
            for url in ("https://a.example/1", "https://www.a.example/2", "https://b.example/1"):
                client.statut(url)
        self.assertEqual(len(attentes), 1)  # seule la 2e requête vers a.example attend
        self.assertGreater(attentes[0], 0.9)


class TestSiteLocal(unittest.TestCase):
    def setUp(self):
        minimum = mock.patch.object(client_http, "DELAI_MIN", 0)  # serveur local : pas d'attente
        minimum.start()
        self.addCleanup(minimum.stop)
        self.requetes = []
        test = self

        class Site(BaseHTTPRequestHandler):
            def repondre(self):
                test.requetes.append((self.command, self.path, time.monotonic()))
                statut, corps = test.pages.get(self.path, (404, b""))
                if self.command == "HEAD" and self.path == "/sans-head":
                    statut = 405
                self.send_response(statut)
                if statut == 301:
                    self.send_header("Location", "/")
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(corps)

            do_GET = do_HEAD = repondre

            def log_message(self, *args):
                pass

        serveur = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.addCleanup(serveur.server_close)
        self.addCleanup(serveur.shutdown)
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        self.base = b = f"http://127.0.0.1:{serveur.server_port}"

        def urlset(*chemins):
            return ("<urlset>" + "".join(f"<url><loc>{b}{c}</loc></url>" for c in chemins)
                    + "<url><loc>https://ailleurs.example/x</loc></url></urlset>").encode()

        index = "".join(f"<sitemap><loc>{b}/{n}</loc></sitemap>" for n in ("s1.xml", "s2.xml.gz"))
        self.pages = {
            "/robots.txt": (200, f"User-agent: *\nDisallow: /prive\nSitemap: {b}/index.xml".encode()),
            "/index.xml": (200, f"<sitemapindex>{index}</sitemapindex>".encode()),
            "/s1.xml": (200, urlset("/", "/blog/a", "/blog/b", "/prive/x")),
            "/s2.xml.gz": (200, gzip.compress(urlset("/ancienne", "/disparue", "/blog/a"))),
            "/": (200, b'<a href="/sans-head#x">1</a><a href="/i.png">2</a><a href="mailto:a@b.c">3</a>'),
            "/blog/a": (200, b"a"), "/blog/b": (200, b"b"), "/sans-head": (200, b"c"),
            "/ancienne": (301, b""),
        }

    def lancer(self, *options):
        """Renvoie (code, lignes de l'inventaire, lignes du contenu)."""
        with tempfile.TemporaryDirectory() as dossier:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = main(["--url", self.base, "--delai", "0", "--dossier", dossier, *options])
            fichiers = sorted(Path(dossier).glob("*.csv"))
            if not fichiers:
                return code, None, None
            lus = {}
            for chemin in fichiers:
                with chemin.open(encoding="utf-8", newline="") as fichier:
                    lus[chemin.name.split("_")[0]] = list(csv.reader(fichier))
            return code, lus["inventaire"], lus["contenu"]

    def test_passage_unique_part_du_sitemap(self):
        code, inventaire, contenu = self.lancer()
        self.assertEqual(code, 0)
        self.assertEqual(inventaire[0], ["url", "section", "statut_http", "sitemap_origine"])
        # Sitemap présent : /sans-head, lié depuis l'accueil mais absent du sitemap, n'est pas suivi.
        # Origine : le premier sitemap qui liste l'URL (/blog/a est dans s1 et s2).
        s1, s2 = f"{self.base}/s1.xml", f"{self.base}/s2.xml.gz"
        self.assertCountEqual(inventaire[1:], [
            [f"{self.base}/", "/", "200", s1],
            [f"{self.base}/blog/a", "/blog/", "200", s1],
            [f"{self.base}/blog/b", "/blog/", "200", s1],
            [f"{self.base}/ancienne", "/", "301", s2],
            [f"{self.base}/disparue", "/", "404", s2],
        ])
        self.assertEqual(len(contenu) - 1, 5)  # une ligne de contenu par URL
        requetes = [(m, c) for m, c, _ in self.requetes]
        self.assertEqual(requetes[0], ("GET", "/robots.txt"))
        self.assertNotIn(("GET", "/prive/x"), requetes)
        self.assertNotIn("HEAD", {m for m, _ in requetes})  # plus de vérification de statut à part
        pages = [c for m, c in requetes if not c.endswith((".txt", ".xml", ".gz"))]
        self.assertEqual(sorted(pages), sorted(["/", "/blog/a", "/blog/b", "/ancienne", "/disparue"]))

    def test_sans_sitemap_les_liens_de_l_accueil(self):
        self.pages["/robots.txt"] = (200, b"User-agent: *\nDisallow: /prive")
        _, inventaire, _ = self.lancer()
        self.assertCountEqual([(l[0], l[3]) for l in inventaire[1:]], [
            (f"{self.base}/", "page de départ"), (f"{self.base}/sans-head", "liens de la page de départ"),
        ])
        self.assertEqual([c for _, c, _ in self.requetes].count("/"), 1)  # accueil lu une fois

    def test_accueil_hors_sitemap(self):
        self.pages["/s1.xml"] = (200, self.pages["/s1.xml"][1].replace(f"<loc>{self.base}/</loc>".encode(), b""))
        _, inventaire, _ = self.lancer()
        origines = {l[0]: l[3] for l in inventaire[1:]}
        self.assertEqual(origines[f"{self.base}/"], "page de départ")
        self.assertTrue(all(origines.values()))  # origine remplie pour chaque URL

    def test_max_pages_garde_toutes_les_urls(self):
        _, inventaire, contenu = self.lancer("--max-pages", "1")
        self.assertEqual(len(inventaire) - 1, 5)
        self.assertTrue(all(l[3] for l in inventaire[1:]))  # origine aussi pour les non visitées
        self.assertEqual(sorted(l[2] for l in inventaire[1:]), [""] * 4 + ["200"])
        self.assertEqual(len(contenu) - 1, 1)

    def test_robots_en_erreur_bloque_toute_collecte(self):
        self.pages["/robots.txt"] = (500, b"")
        self.assertEqual(self.lancer(), (1, None, None))
        self.assertEqual({chemin for _, chemin, _ in self.requetes}, {"/robots.txt"})

    def test_cadence_meme_domaine(self):
        client = ClientPoli(delai=0.2)
        for _ in range(2):
            client.statut(f"{self.base}/")
        pages = [t for _, chemin, t in self.requetes if chemin == "/"]
        self.assertGreaterEqual(pages[1] - pages[0], 0.18)

    def test_crawl_delay_plus_long_l_emporte(self):
        self.pages["/robots.txt"] = (200, b"User-agent: *\nCrawl-delay: 7\n")
        client = ClientPoli(delai=1)
        client.robots(self.base)
        self.assertEqual(client.delai_pour(self.base), 7)
        self.assertEqual(client.delai_pour("https://autre.example/"), 1)  # ce domaine seulement


if __name__ == "__main__":
    unittest.main()
