"""Collecte testée de bout en bout contre un mini-site servi en local (aucun accès Internet)."""

import contextlib
import csv
import email.utils
import gzip
import io
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from src.collecte import client as client_http
from src.collecte.__main__ import main
from src.collecte.anti_robot import verification_anti_robot
from src.collecte.client import Cadence, ClientPoli
from src.collecte import echantillon
from src.collecte import pages as pages_collecte
from src.collecte.echantillon import echantillonner, ordre_de_visite, rangs
from src.collecte.langues import filtrer_langue
from src.collecte.rejouer import main as main_rejeu
from src.collecte.pages import delai_valide
from src.collecte.pages import main as main_pages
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


class TestEchantillon(unittest.TestCase):
    def inventaire(self, produits=1450):
        return ([{"url": f"https://x.fr/p/{i}", "section": "/p/"} for i in range(produits)]
                + [{"url": f"https://x.fr/c/{i}", "section": "/c/"} for i in range(10)])

    def test_jusqu_a_1000_urls_site_entier(self):
        inventaire = self.inventaire(990)  # 1 000 URLs au total : seuil compris
        gardees, effectifs = echantillonner(inventaire, 200)
        self.assertEqual(gardees, inventaire)
        self.assertEqual(effectifs, {"/p/": (990, 990), "/c/": (10, 10)})

    def test_au_dessus_de_1000_urls_echantillon(self):
        gardees, effectifs = echantillonner(self.inventaire(991), 200)  # 1 001 URLs
        self.assertEqual(effectifs, {"/p/": (991, 200), "/c/": (10, 10)})
        self.assertEqual(len(gardees), 210)

    def test_reparti_sur_toute_la_section_petites_sections_entieres(self):
        gardees, effectifs = echantillonner(self.inventaire(), 200, seuil_entier=0)
        self.assertEqual(effectifs, {"/p/": (1450, 200), "/c/": (10, 10)})
        produits = [int(e["url"].rsplit("/", 1)[1]) for e in gardees if e["section"] == "/p/"]
        self.assertEqual(produits, [i * 1450 // 200 for i in range(200)])  # une sur k ≈ 7,25
        self.assertEqual((produits[0], produits[-1]), (0, 1442))  # du début à la fin, pas les 200 premières
        self.assertLessEqual(max(b - a for a, b in zip(produits, produits[1:])), 8)
        self.assertEqual(len([e for e in gardees if e["section"] == "/c/"]), 10)
        self.assertEqual(gardees, sorted(gardees, key=self.inventaire().index))  # ordre de l'inventaire

    def test_reproductible(self):
        self.assertEqual(echantillonner(self.inventaire(), 200), echantillonner(self.inventaire(), 200))
        self.assertEqual(rangs(5, 200), [0, 1, 2, 3, 4])
        with self.assertRaises(ValueError):
            rangs(5, 0)

    def test_page_de_depart_toujours_gardee(self):
        inventaire = [{"url": f"https://x.fr/{i}", "section": "/"} for i in range(10)]
        gardees, effectifs = echantillonner(inventaire, 2, toujours={"https://x.fr/3"}, seuil_entier=0)
        self.assertEqual([e["url"] for e in gardees], ["https://x.fr/0", "https://x.fr/3", "https://x.fr/5"])
        self.assertEqual(effectifs, {"/": (10, 3)})


class TestOrdreDeVisite(unittest.TestCase):
    def inventaire(self):
        return ([{"url": f"/p/{i}", "section": "/p/"} for i in range(331)]
                + [{"url": f"/c/{i}", "section": "/c/"} for i in range(239)]
                + [{"url": f"/a/{i}", "section": "/a/"} for i in range(44)])

    def test_permutation_complete_et_reproductible(self):  # test 8
        entrees = self.inventaire()
        ordre = ordre_de_visite(entrees)
        self.assertEqual(sorted(ordre), list(range(len(entrees))))  # chaque page une fois
        self.assertEqual(ordre, ordre_de_visite(self.inventaire()))
        self.assertEqual(ordre_de_visite([]), [])

    def test_coupure_a_208_repartie_sur_les_sections(self):  # test 8
        entrees = self.inventaire()
        vues = [entrees[p]["section"] for p in ordre_de_visite(entrees)[:208]]
        self.assertEqual({s: vues.count(s) for s in ("/p/", "/c/", "/a/")}, {"/p/": 112, "/c/": 80, "/a/": 16})
        # Aujourd'hui, sans cet ordre : 208 produits et aucune autre page.
        premieres = [e["section"] for e in entrees[:208]]
        self.assertEqual((premieres.count("/p/"), premieres.count("/c/")), (208, 0))
        # Les pages vues d'une section s'étalent du début à la fin, pas les premières seulement.
        produits = sorted(entrees[p]["url"] for p in ordre_de_visite(entrees)[:208] if entrees[p]["section"] == "/p/")
        rangs_vus = sorted(int(u.rsplit("/", 1)[1]) for u in produits)
        self.assertEqual(rangs_vus[0], 0)
        self.assertGreater(rangs_vus[-1], 300)


class TestLangue(unittest.TestCase):
    def test_gardees_et_exclues(self):  # test 1
        base = "https://x.fr"
        gardees = ["/", "/produits/a", "/fr/", "/fr/cat/a", "/fr-fr/a", "/FR/b", "/fr_fr/c"]
        exclues = {"/nl/a": "/nl/", "/nl/b": "/nl/", "/be/a": "/be/", "/en/a": "/en/",
                   "/fr-be/a": "/fr-be/", "/fr-BE/b": "/fr-be/", "/de_ch/a": "/de_ch/"}
        urls = [base + c for c in (*gardees, *exclues)]
        resultat, comptes = filtrer_langue(urls, "fr")
        self.assertEqual(resultat, [base + c for c in gardees])
        self.assertEqual(comptes, {"/be/": 1, "/de_ch/": 1, "/en/": 1, "/fr-be/": 2, "/nl/": 2})
        self.assertEqual(filtrer_langue(urls, "toutes"), (urls, {}))  # filtre désactivé
        self.assertEqual(filtrer_langue([base + "/nl/a", base + "/fr/a"], "nl")[0], [base + "/nl/a"])

    def test_deux_lettres_hors_liste_gardees(self):  # test 2
        urls = ["https://x.fr/bb/a", "https://x.fr/zz-yy/a", "https://x.fr/fr-bb/a", "https://x.fr/nl-bb/a"]
        self.assertEqual(filtrer_langue(urls, "fr"), (urls, {}))  # aucun de ces dossiers n'est une langue

    def test_filtre_avant_le_seuil_des_1000_urls(self):  # test 3
        francais = [{"url": f"https://x.fr/fr/p/{i}", "section": "/fr/p/"} for i in range(480)]
        etranger = ([{"url": f"https://x.fr/nl/p/{i}", "section": "/nl/p/"} for i in range(461)]
                    + [{"url": f"https://x.fr/be/p/{i}", "section": "/be/p/"} for i in range(461)])
        inventaire = francais + etranger  # 1 402 URL
        self.assertEqual(len(inventaire), 1402)
        gardees, exclues = filtrer_langue((e["url"] for e in inventaire), "fr")
        self.assertEqual((len(gardees), sum(exclues.values())), (480, 922))
        retenues = [e for e in inventaire if e["url"] in set(gardees)]
        pages, effectifs = echantillonner(retenues, 200)
        self.assertEqual(len(pages), 480)  # 480 ≤ 1 000 : site entier, aucune réduction
        self.assertEqual(effectifs, {"/fr/p/": (480, 480)})
        _, sans_filtre = echantillonner(inventaire, 200)  # sans le filtre : 1 402 > 1 000, échantillonné
        self.assertEqual(sans_filtre["/fr/p/"], (480, 200))


class TestRecul429(unittest.TestCase):
    """Sans réseau : la session est simulée et `time.sleep` enregistre les attentes sans dormir."""

    def client(self, *reponses):
        client = ClientPoli(delai=1.0)
        file = list(reponses)
        client._session.request = mock.Mock(side_effect=lambda *a, **k: file.pop(0) if len(file) > 1 else file[0])
        return client

    @staticmethod
    def reponse(statut, **entetes):
        return mock.MagicMock(status_code=statut, headers=entetes)

    def attentes(self, client, url="https://a.example/p"):
        dormi = []
        # Le temps ne passe pas : la cadence est neutralisée pour ne relever que les reculs.
        with (mock.patch("src.collecte.client.time.sleep", side_effect=dormi.append),
              mock.patch.object(Cadence, "attendre")):
            reponse = client._requete("GET", url)
        return reponse, dormi

    def test_429_comptes_par_domaine(self):
        cadence = Cadence()
        client = ClientPoli(delai=1.0, cadence=cadence)
        client._session.request = mock.Mock(side_effect=[
            self.reponse(429), self.reponse(429), self.reponse(200), self.reponse(200)])
        with (mock.patch("src.collecte.client.time.sleep"), mock.patch.object(Cadence, "attendre")):
            client._requete("GET", "https://a.example/p")  # 2 x 429 puis 200
            client._requete("GET", "https://www.b.example/p")
        self.assertEqual((cadence.reponses_429("a.example"), cadence.reponses_429("b.example")), (2, 0))

    def test_429_puis_200_attend_30_s_et_double_le_delai(self):  # test 4
        client = self.client(self.reponse(429), self.reponse(200))
        reponse, attentes = self.attentes(client)
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(attentes, [30])
        self.assertEqual(client.delai_pour("https://a.example/"), 2.0)
        self.assertEqual(client._session.request.call_count, 2)

    def test_retry_after_en_secondes_et_en_date_http(self):  # test 5
        client = self.client(self.reponse(429, **{"Retry-After": "7"}), self.reponse(200))
        self.assertEqual(self.attentes(client)[1], [7])
        date = email.utils.format_datetime(datetime.now(timezone.utc) + timedelta(seconds=45), usegmt=True)
        client = self.client(self.reponse(503, **{"Retry-After": date}), self.reponse(200))
        reponse, attentes = self.attentes(client)
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(len(attentes), 1)
        self.assertTrue(43 <= attentes[0] <= 45, attentes)

    def test_503_sans_retry_after_n_est_pas_un_recul(self):
        client = self.client(self.reponse(503))
        reponse, attentes = self.attentes(client)
        self.assertEqual((reponse.status_code, attentes, client._session.request.call_count), (503, [], 1))

    def test_retry_after_au_dela_de_600_s_arrete_sans_attendre(self):  # test 5
        client = self.client(self.reponse(429, **{"Retry-After": "601"}), self.reponse(200))
        reponse, attentes = self.attentes(client)
        self.assertEqual((reponse.status_code, attentes), (429, []))
        self.assertEqual(client._session.request.call_count, 1)  # aucune relance

    def test_429_permanent_30_60_120_puis_abandon(self):  # test 6
        client = self.client(self.reponse(429))
        reponse, attentes = self.attentes(client)
        self.assertEqual((reponse.status_code, attentes), (429, [30, 60, 120]))
        self.assertEqual(client._session.request.call_count, 4)  # première requête + 3 relances
        self.assertEqual(client.delai_pour("https://a.example/"), 8.0)  # 1 → 2 → 4 → 8, plafond 8

    def test_le_recul_d_un_domaine_ne_ralentit_pas_un_autre(self):  # test 7
        cadence = Cadence()
        a, b = ClientPoli(1.0, cadence), ClientPoli(1.0, cadence)
        a._session.request = mock.Mock(side_effect=[self.reponse(429), self.reponse(200)])
        with mock.patch("src.collecte.client.time.sleep"), mock.patch.object(Cadence, "attendre"):
            a._requete("GET", "https://a.example/")
        self.assertEqual(b.delai_pour("https://a.example/"), 2.0)  # même cadence partagée : le domaine a reculé
        self.assertEqual(b.delai_pour("https://b.example/"), 1.0)  # un autre domaine, non

    def test_le_recul_ne_descend_jamais_sous_le_crawl_delay(self):
        client = ClientPoli(1.0)
        client._crawl_delay["a.example"] = 10.0
        client._session.request = mock.Mock(side_effect=[self.reponse(429), self.reponse(200)])
        with mock.patch("src.collecte.client.time.sleep"), mock.patch.object(Cadence, "attendre"):
            client._requete("GET", "https://a.example/")
        self.assertEqual(client.delai_pour("https://a.example/"), 10.0)


class TestAntiRobot(unittest.TestCase):
    def test_pages_de_blocage_reconnues(self):
        self.assertEqual(verification_anti_robot(
            b"<html><head><title>Just a moment...</title></head><body></body></html>"), "Cloudflare")
        self.assertEqual(verification_anti_robot(
            b"<title> Un instant\xe2\x80\xa6 </title>"), "Cloudflare")
        self.assertEqual(verification_anti_robot(
            b"<script>window._cf_chl_opt={cType:'managed'}</script>"), "Cloudflare")
        self.assertEqual(verification_anti_robot(
            b'<script src="https://ct.captcha-delivery.com/c.js"></script>'), "DataDome")
        self.assertEqual(verification_anti_robot(
            b'<meta http-equiv="refresh" content="0;/.well-known/sgcaptcha/?r=%2F">'), "SiteGround")
        self.assertEqual(verification_anti_robot(
            b'<iframe id="main-iframe" src="/_Incapsula_Resource?x=1"></iframe>'), "Imperva")

    def test_pages_normales_non_signalees(self):
        # Script de protection et reCAPTCHA de formulaire sur une vraie page : pas un blocage.
        normale = (b"<title>Savon artisanal</title><script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'>"
                   b"</script><script src='https://js.datadome.co/tags.js'></script>"
                   b"<div class='g-recaptcha'></div><script src='/_Incapsula_Resource?SWJIYLWA=1'></script>"
                   b"<p>Savon au lait de chevre.</p>")
        self.assertEqual(verification_anti_robot(normale), "")


class TestCadencePartagee(unittest.TestCase):
    def test_deux_clients_en_parallele_respectent_le_delai_du_domaine(self):
        minimum = mock.patch.object(client_http, "DELAI_MIN", 0)
        minimum.start()
        self.addCleanup(minimum.stop)
        cadence, instants, verrou = Cadence(), [], threading.Lock()

        def requete(*args, **kwargs):
            with verrou:
                instants.append(time.monotonic())
            return mock.MagicMock(status_code=200, headers={})

        clients = [ClientPoli(0.2, cadence) for _ in range(2)]
        for client in clients:
            client._session.request = requete
        fils = [threading.Thread(target=lambda c=c: [c._requete("GET", "https://a.example/") for _ in range(3)])
                for c in clients]
        for fil in fils:
            fil.start()
        for fil in fils:
            fil.join()
        instants.sort()
        self.assertEqual(len(instants), 6)
        self.assertGreaterEqual(min(b - a for a, b in zip(instants, instants[1:])), 0.19)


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
                for nom, valeur in getattr(test, "entetes", {}).get(self.path, {}).items():
                    self.send_header(nom, valeur)
                if statut == 301:
                    self.send_header("Location", "/")
                if corps.startswith(b"<html"):
                    self.send_header("Content-Type", "text/html")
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
            self.effectifs = lus.get("sections")
            self.langues = lus.get("langues")
            return code, lus["inventaire"], lus["contenu"]

    def test_passage_unique_part_du_sitemap(self):
        code, inventaire, contenu = self.lancer()
        self.assertEqual(code, 0)
        self.assertEqual(inventaire[0], ["url", "section", "statut_http", "sitemap_origine"])
        # /sans-head, lié depuis l'accueil mais absent du sitemap, est ajouté (origine : les liens).
        # Origine : le premier sitemap qui liste l'URL (/blog/a est dans s1 et s2).
        s1, s2 = f"{self.base}/s1.xml", f"{self.base}/s2.xml.gz"
        self.assertCountEqual(inventaire[1:], [
            [f"{self.base}/", "/", "200", s1],
            [f"{self.base}/blog/a", "/blog/", "200", s1],
            [f"{self.base}/blog/b", "/blog/", "200", s1],
            [f"{self.base}/ancienne", "/", "301", s2],
            [f"{self.base}/disparue", "/", "404", s2],
            [f"{self.base}/sans-head", "/", "200", "liens de la page de départ"],
        ])
        self.assertEqual(len(contenu) - 1, 6)  # une ligne de contenu par URL
        requetes = [(m, c) for m, c, _ in self.requetes]
        self.assertEqual(requetes[0], ("GET", "/robots.txt"))
        self.assertNotIn(("GET", "/prive/x"), requetes)
        self.assertNotIn("HEAD", {m for m, _ in requetes})  # plus de vérification de statut à part
        pages = [c for m, c in requetes if not c.endswith((".txt", ".xml", ".gz"))]
        self.assertEqual(sorted(pages), sorted(["/", "/blog/a", "/blog/b", "/ancienne", "/disparue", "/sans-head"]))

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

    def test_echantillon_par_section_garde_toutes_les_urls(self):
        with mock.patch.object(echantillon, "SEUIL_ENTIER", 4):  # 5 URLs : au-dessus du seuil
            _, inventaire, contenu = self.lancer("--par-section", "1")
        self.assertEqual(len(inventaire) - 1, 6)
        self.assertTrue(all(l[3] for l in inventaire[1:]))  # origine aussi pour les non visitées
        visitees = {l[0]: l[2] for l in inventaire[1:] if l[2]}
        # Une URL par section : l'accueil pour « / », la première de « /blog/ ».
        self.assertEqual(visitees, {f"{self.base}/": "200", f"{self.base}/blog/a": "200"})
        self.assertEqual(len(contenu) - 1, 2)
        self.assertEqual(self.effectifs, [["section", "urls_total", "urls_echantillon"],
                                          ["/", "4", "1"], ["/blog/", "2", "1"]])

    def test_inventaire_existant_meme_echantillonnage(self):
        with tempfile.TemporaryDirectory() as dossier:
            inventaire = Path(dossier) / "inventaire_local.csv"
            lignes = [["url", "section", "statut_http"]] + [
                [f"{self.base}{c}", s, ""] for c, s in
                (("/", "/"), ("/ancienne", "/"), ("/disparue", "/"), ("/blog/a", "/blog/"), ("/blog/b", "/blog/"))]
            with inventaire.open("w", newline="", encoding="utf-8") as fichier:
                csv.writer(fichier).writerows(lignes)
            sortie = Path(dossier) / "contenu_local.csv"
            with (contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()),
                  mock.patch.object(echantillon, "SEUIL_ENTIER", 4)):
                main_pages(["--inventaire", str(inventaire), "--delai", "0", "--par-section", "1",
                            "--sortie", str(sortie)])
            with sortie.open(encoding="utf-8") as fichier:
                self.assertEqual([l["url"].removeprefix(self.base) for l in csv.DictReader(fichier)],
                                 ["/", "/blog/a"])
            with (Path(dossier) / "sections_local.csv").open(encoding="utf-8") as fichier:
                self.assertEqual(list(csv.reader(fichier))[1:], [["/", "3", "1"], ["/blog/", "2", "1"]])

    def test_contenu_identique_quel_que_soit_l_ordre_de_visite(self):  # test 9
        _, _, normal = self.lancer()
        with mock.patch.object(pages_collecte, "ordre_de_visite",
                               side_effect=lambda e: list(reversed(range(len(e))))):
            _, _, inverse = self.lancer()
        self.assertEqual(normal[0], inverse[0])
        colonne = normal[0].index("collecte_le") if "collecte_le" in normal[0] else None

        def sans_date(lignes):
            return [[c for i, c in enumerate(l) if i != colonne] for l in lignes]

        self.assertEqual(sans_date(normal), sans_date(inverse))  # sans coupure : même CSV, même ordre
        self.assertEqual([l[0] for l in normal[1:]], [l[0] for l in inverse[1:]])

    def test_rejeu_refait_la_collecte_sans_requete(self):  # test 10
        self.pages["/page-a"] = (200, b"<html><title>A</title><h1>Savon</h1><p>savon noir doux</p></html>")
        self.pages["/page-b"] = (200, b"<html><title>B</title><h1>Argan</h1><p>huile d'argan bio</p></html>")
        self.pages["/vieux"] = (301, b"")  # redirection interne vers l'accueil, déjà listé
        self.pages["/image"] = (200, b"\x89PNG")  # page non HTML
        s1 = self.pages["/s1.xml"][1].replace(
            b"</urlset>", "".join(f"<url><loc>{self.base}{c}</loc></url>" for c in ("/page-a", "/page-b", "/vieux", "/image")).encode() + b"</urlset>")
        self.pages["/s1.xml"] = (200, s1)
        self.entetes = {"/page-a": {"Content-Type": "text/html; charset=utf-8"},
                        "/page-b": {"Content-Type": "text/html"}, "/image": {"Content-Type": "image/png"}}
        with tempfile.TemporaryDirectory() as dossier:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = main(["--url", self.base, "--delai", "0", "--dossier", dossier])
            self.assertEqual(code, 0)
            racine = Path(dossier)
            site = next(racine.glob("inventaire_*.csv")).stem.removeprefix("inventaire_")
            lire = lambda chemin: list(csv.DictReader(chemin.open(encoding="utf-8", newline="")))
            collecte = lire(racine / f"contenu_{site}.csv")
            index = lire(racine / f"html_{site}.csv")
            self.assertEqual([i["url"] for i in index], [c["url"] for c in collecte])  # tout l'échantillon
            par_url = {i["url"].removeprefix(self.base): i for i in index}
            self.assertEqual(par_url["/disparue"]["statut_http"], "404")
            self.assertEqual(par_url["/disparue"]["fichier"], "")  # 404 : rien d'archivé, ligne gardée
            self.assertIn("déjà listée", par_url["/vieux"]["erreur"])  # redirection interne
            self.assertEqual(par_url["/vieux"]["fichier"], "")
            self.assertIn("pas du HTML", par_url["/image"]["erreur"])  # page non HTML
            self.assertEqual(par_url["/image"]["fichier"], "")
            self.assertTrue(par_url["/page-a"]["fichier"].endswith(".html.gz"))
            self.assertEqual(par_url["/page-a"]["encodage"], "utf-8")
            self.assertRegex(par_url["/page-a"]["collecte_le"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
            self.assertEqual(sum(bool(i["fichier"]) for i in index), len([c for c in collecte if c["mots"] != ""]))

            avant = len(self.requetes)
            rejoue = racine / "rejoue.csv"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                main_rejeu(["--dossier", dossier, "--site", site, "--sortie", str(rejoue)])
            self.assertEqual(len(self.requetes), avant)  # aucune requête reçue par le serveur
            self.assertEqual(rejoue.read_bytes(), (racine / f"contenu_{site}.csv").read_bytes())  # identique, octet pour octet

    def lancer_dossier(self, dossier, *options):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return main(["--url", self.base, "--delai", "0", "--dossier", dossier, *options])

    @staticmethod
    def lire_csv(chemin):
        with Path(chemin).open(encoding="utf-8", newline="") as fichier:
            return list(csv.DictReader(fichier))

    def test_liens_de_l_accueil_absents_du_sitemap(self):  # étape 003, §3.1 et amendement 1
        self.pages["/"] = (200, b'<a href="/sans-head">1</a><a href="/blog/a/">2</a>'
                                b'<a href="/blog/b?variant=1">3</a><a href="/Blog.asp?PBMInit=1">4</a>'
                                b'<a href="/prive/y">5</a>')
        self.pages["/Blog.asp?PBMInit=1"] = (200, b"d")
        _, inventaire, _ = self.lancer()
        origines = {l[0].removeprefix(self.base): l[3] for l in inventaire[1:]}
        s1 = f"{self.base}/s1.xml"
        self.assertEqual(origines["/sans-head"], "liens de la page de départ")
        self.assertEqual(origines["/Blog.asp?PBMInit=1"], "liens de la page de départ")  # gardé
        self.assertEqual(origines["/blog/a"], s1)  # l'URL du sitemap est conservée, pas la barre finale
        self.assertEqual(origines["/blog/b"], s1)
        self.assertEqual(len(origines), 7)  # 5 du sitemap + 2 liens ; /prive/y interdit, doublons écartés
        demandes = [c for _, c, _ in self.requetes]
        for ecarte in ("/blog/a/", "/blog/b?variant=1", "/prive/y"):
            self.assertNotIn(ecarte, demandes)

    def test_lien_deja_au_sitemap_sous_une_autre_ecriture(self):
        from src.collecte.decouverte import _cle, _deja_listee
        listees = {_cle(u) for u in ("https://exemple.fr/produits/savon", "https://exemple.fr/p/x?a=1")}
        for lien in ("http://exemple.fr/produits/savon", "https://www.exemple.fr/produits/savon",
                     "https://exemple.fr/produits/savon/", "https://exemple.fr/produits/savon?variant=1",
                     "http://www.exemple.fr/p/x/?a=1"):
            self.assertTrue(_deja_listee(lien, listees), lien)
        for lien in ("https://exemple.fr/produits/argan", "https://exemple.fr/p/x?a=2",
                     "https://exemple.fr/Blog.asp?PBMInit=1", "https://autre.fr/produits/savon"):
            self.assertFalse(_deja_listee(lien, listees), lien)

    def test_arret_brutal_l_index_contient_les_pages_recues(self):  # étape 003, §3.2
        for chemin in ("/blog/a", "/blog/b", "/sans-head"):
            self.pages[chemin] = (200, b"<html><title>t</title><p>page " + chemin.encode() + b"</p></html>")
        vrai, appels = pages_collecte.recuperer, []

        def coupe(*args, **kwargs):
            if len(appels) == 2:
                raise SystemExit("PC éteint")  # n'est pas une Exception : rien ne le rattrape
            appels.append(args[1])
            return vrai(*args, **kwargs)

        with tempfile.TemporaryDirectory() as dossier, \
                mock.patch.object(pages_collecte, "recuperer", side_effect=coupe):
            with self.assertRaises(SystemExit):
                self.lancer_dossier(dossier)
            index = self.lire_csv(next(Path(dossier).glob("html_*.csv")))
            urls = {i["url"] for i in index}
            self.assertEqual(len(index), 3)  # l'accueil (lu à la découverte) et 2 pages visitées
            self.assertTrue(set(appels) <= urls and f"{self.base}/" in urls)
            archives = {f.name for f in Path(dossier).glob("html_*/*.html.gz")}
            self.assertTrue(archives)
            self.assertEqual(archives, {i["fichier"] for i in index if i["fichier"]})  # chaque fichier a son adresse

    def test_rejeu_reanalyse_une_page_en_analyse_impossible(self):  # étape 003, §3.3
        self.pages["/blog/a"] = (200, b"<html><title>A</title><p>BOOM savon</p></html>")
        vrai = pages_collecte.analyser

        def casse(corps, *args, **kwargs):
            if b"BOOM" in corps:
                raise ValueError("analyseur cassé")
            return vrai(corps, *args, **kwargs)

        with tempfile.TemporaryDirectory() as dossier:
            with mock.patch.object(pages_collecte, "analyser", side_effect=casse):
                self.lancer_dossier(dossier)
            racine = Path(dossier)
            site = next(racine.glob("inventaire_*.csv")).stem.removeprefix("inventaire_")
            avant = {l["url"].removeprefix(self.base): l for l in self.lire_csv(racine / f"contenu_{site}.csv")}
            self.assertEqual(avant["/blog/a"]["erreur"], "analyse impossible (ValueError)")
            self.assertEqual(avant["/blog/a"]["mots"], "")
            index = {i["url"].removeprefix(self.base): i for i in self.lire_csv(racine / f"html_{site}.csv")}
            self.assertNotEqual(index["/blog/a"]["fichier"], "")  # archivée malgré l'échec
            n = len(self.requetes)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                main_rejeu(["--dossier", dossier, "--site", site, "--sortie", str(racine / "rejoue.csv")])
            apres = {l["url"].removeprefix(self.base): l for l in self.lire_csv(racine / "rejoue.csv")}
            self.assertEqual(len(self.requetes), n)  # aucune requête
            self.assertEqual(apres["/blog/a"]["erreur"], "")
            self.assertNotEqual(apres["/blog/a"]["mots"], "")
            self.assertEqual(apres["/blog/a"]["url_finale"], f"{self.base}/blog/a")
            self.assertEqual(apres["/blog/b"], avant["/blog/b"])  # les autres lignes ne bougent pas

    def test_rejeu_identique_pour_une_page_windows_1252(self):  # étape 003, §3 (relecture 002)
        texte = "<html><title>Prix</title><h1>Crème</h1><p>Savon à 12 € l'unité, très doux</p></html>"
        self.pages["/page-w"] = (200, texte.encode("cp1252"))
        self.entetes = {"/page-w": {"Content-Type": "text/html; charset=windows-1252"}}
        s1 = self.pages["/s1.xml"][1].replace(b"</urlset>", f"<url><loc>{self.base}/page-w</loc></url></urlset>".encode())
        self.pages["/s1.xml"] = (200, s1)
        with tempfile.TemporaryDirectory() as dossier:
            self.lancer_dossier(dossier)
            racine = Path(dossier)
            site = next(racine.glob("inventaire_*.csv")).stem.removeprefix("inventaire_")
            ligne = next(l for l in self.lire_csv(racine / f"contenu_{site}.csv") if l["url"].endswith("/page-w"))
            self.assertIn("12 € l'unité, très doux", ligne["texte"])
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                main_rejeu(["--dossier", dossier, "--site", site, "--sortie", str(racine / "rejoue.csv")])
            self.assertEqual((racine / "rejoue.csv").read_bytes(), (racine / f"contenu_{site}.csv").read_bytes())

    def test_langue_de_bout_en_bout(self):
        s1 = self.pages["/s1.xml"][1].replace(
            b"</urlset>", f"<url><loc>{self.base}/nl/a</loc></url><url><loc>{self.base}/en/b</loc></url></urlset>".encode())
        self.pages["/s1.xml"] = (200, s1)
        self.pages["/nl/a"] = self.pages["/en/b"] = (200, b"x")
        _, inventaire, contenu = self.lancer()
        self.assertEqual(len(inventaire) - 1, 8)  # l'inventaire garde toutes les URLs découvertes
        self.assertEqual(len(contenu) - 1, 6)  # seules les pages françaises sont visitées
        self.assertNotIn("/nl/a", [c for _, c, _ in self.requetes])
        self.assertNotIn("/en/b", [c for _, c, _ in self.requetes])
        self.assertEqual(self.langues, [["prefixe", "urls_exclues"], ["/en/", "1"], ["/nl/", "1"]])
        self.assertEqual(self.effectifs[1:], [["/", "4", "4"], ["/blog/", "2", "2"]])

    def test_sous_le_seuil_site_entier_malgre_par_section(self):
        _, inventaire, contenu = self.lancer("--par-section", "1")  # 6 URLs, seuil 1 000
        self.assertEqual(len(contenu) - 1, 6)
        self.assertEqual(self.effectifs[1:], [["/", "4", "4"], ["/blog/", "2", "2"]])

    def lancer_sans_dormir(self):
        dormi = []
        with (mock.patch("src.collecte.client.time.sleep", side_effect=dormi.append),
              mock.patch.object(Cadence, "attendre")):
            _, _, contenu = self.lancer()
        return contenu, dormi

    def test_429_permanent_arrete_le_site_tout_de_suite(self):  # test 6
        self.pages["/blog/a"] = (429, b"")
        contenu, attentes = self.lancer_sans_dormir()
        demandes = [c for _, c, _ in self.requetes]
        self.assertEqual(attentes, [30, 60, 120])
        self.assertEqual(demandes.count("/blog/a"), 4)
        self.assertNotIn("/blog/b", demandes)  # aucune requête après l'arrêt
        erreurs = {l[0].removeprefix(self.base): l[3] for l in contenu[1:]}
        self.assertEqual(erreurs["/blog/a"], "HTTP 429")
        for chemin in ("/blog/b", "/ancienne", "/disparue"):
            self.assertEqual(erreurs[chemin], "non visitée (arrêt : 429 persistant)")

    def test_retry_after_de_601_s_arrete_le_site(self):  # test 5
        self.pages["/blog/a"] = (429, b"")
        self.entetes = {"/blog/a": {"Retry-After": "601"}}
        contenu, attentes = self.lancer_sans_dormir()
        demandes = [c for _, c, _ in self.requetes]
        self.assertEqual((attentes, demandes.count("/blog/a")), ([], 1))
        self.assertNotIn("/blog/b", demandes)

    def test_verification_anti_robot_en_200_arrete_le_site(self):
        self.pages["/blog/a"] = (200, b"<html><head><title>Just a moment...</title></head></html>")
        _, _, contenu = self.lancer()
        erreurs = {l[0].removeprefix(self.base): l[3] for l in contenu[1:]}
        self.assertEqual(erreurs["/"], "")
        self.assertEqual(erreurs["/blog/a"], "vérification anti-robot (Cloudflare, HTTP 200)")
        self.assertEqual(contenu[0][11], "mots")
        self.assertEqual([l[11] for l in contenu[1:] if l[0].endswith("/blog/a")], [""])  # pas analysée
        for chemin in ("/blog/b", "/ancienne", "/disparue"):
            self.assertEqual(erreurs[chemin], "non visitée (arrêt : vérification anti-robot)")
        demandes = [c for _, c, _ in self.requetes]
        self.assertNotIn("/blog/b", demandes)  # aucune requête après le blocage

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
