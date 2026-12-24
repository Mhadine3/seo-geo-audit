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

from src.collecte.__main__ import main
from src.collecte.client import ClientPoli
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


class TestSiteLocal(unittest.TestCase):
    def setUp(self):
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
        with tempfile.TemporaryDirectory() as dossier:
            sortie = Path(dossier) / "inventaire.csv"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = main(["--url", self.base, "--delai", "0", "--sortie", str(sortie), *options])
            if not sortie.exists():
                return code, None
            with sortie.open(encoding="utf-8", newline="") as fichier:
                return code, list(csv.reader(fichier))

    def test_inventaire_csv(self):
        code, lignes = self.lancer()
        self.assertEqual(code, 0)
        self.assertEqual(lignes[0], ["url", "section", "statut_http"])
        self.assertCountEqual(lignes[1:], [
            [f"{self.base}/", "/", "200"],
            [f"{self.base}/sans-head", "/", "200"],
            [f"{self.base}/blog/a", "/blog/", "200"],
            [f"{self.base}/blog/b", "/blog/", "200"],
            [f"{self.base}/ancienne", "/", "301"],
            [f"{self.base}/disparue", "/", "404"],
        ])
        chemins = [chemin for _, chemin, _ in self.requetes]
        self.assertEqual(chemins[0], "/robots.txt")
        self.assertNotIn("/prive/x", chemins)

    def test_max_statuts_garde_toutes_les_urls(self):
        _, lignes = self.lancer("--max-statuts", "1")
        self.assertEqual(len(lignes) - 1, 6)
        self.assertEqual([ligne[2] for ligne in lignes[1:]], ["200"] + [""] * 5)

    def test_robots_en_erreur_bloque_toute_collecte(self):
        self.pages["/robots.txt"] = (500, b"")
        self.assertEqual(self.lancer(), (1, None))
        self.assertEqual({chemin for _, chemin, _ in self.requetes}, {"/robots.txt"})

    def test_cadence(self):
        client = ClientPoli(delai=0.2)
        for _ in range(2):
            client.statut(f"{self.base}/")
        instants = [t for _, _, t in self.requetes]
        for avant, apres in zip(instants, instants[1:]):
            self.assertGreaterEqual(apres - avant, 0.18)

    def test_crawl_delay_plus_long_l_emporte(self):
        self.pages["/robots.txt"] = (200, b"User-agent: *\nCrawl-delay: 7\n")
        client = ClientPoli(delai=1)
        client.robots(self.base)
        self.assertEqual(client.delai, 7)


if __name__ == "__main__":
    unittest.main()
