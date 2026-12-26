"""Lecture des pages enregistrées, API Brave et Apify simulées, fusion des trois moteurs.

Les pages reprennent la structure relevée sur Google et Bing le 24/12/2026, sites inventés.
"""

import base64
import contextlib
import csv
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.recherche import __main__ as cli
from src.recherche import apify, brave
from src.recherche.captures import CaptureErreur, lire
from src.recherche.fusion import fusionner


def google(requete, *urls):
    liens = "".join(f'<div><a href="{u}"><h3>t</h3></a><a href="{u}#2">sans h3</a></div>' for u in urls)
    return f"""<html><head><title>{requete} - Recherche Google</title></head><body>
      <div id="tads"><a href="https://pub.fr/"><h3>pub</h3></a></div>
      <div id="search"><div id="rso">
        <div data-initq="x"><a href="https://question.fr/"><h3>q</h3></a></div>{liens}
        <a href="/search?q=autre"><h3>interne</h3></a></div></div></body></html>""".encode()


def bing(requete, *urls):
    def lien(u):
        code = base64.urlsafe_b64encode(u.encode()).decode().rstrip("=")
        return f'<h2><a href="https://www.bing.com/ck/a?!&amp;&amp;p=1&amp;u=a1{code}&amp;ntb=1">t</a></h2>'
    resultats = "".join(f'<li class="b_algo">{lien(u)}</li>' for u in urls)
    return f"""<html><head><title>{requete} - Recherche</title></head><body><ol id="b_results">
      <li class="b_ad">{lien("https://pub.fr/")}</li>{resultats}
      <li class="b_ans b_vidAns">{lien("https://video.fr/")}</li></ol></body></html>""".encode()


class TestCaptures(unittest.TestCase):
    def test_resultats_naturels_seulement(self):
        attendu = ["https://a.fr/x?y=1", "https://b.fr/é"]
        self.assertEqual(lire(google("savon", "https://a.fr/x?y=1", "/url?q=https://b.fr/%C3%A9&sa=U"),
                              "google", "savon"), attendu)
        self.assertEqual(lire(bing("savon", *attendu), "bing", "Savon"), attendu)

    def test_mauvaise_page_refusee(self):
        with self.assertRaises(CaptureErreur):
            lire(google("shampoing", "https://a.fr/"), "google", "savon")
        with self.assertRaises(CaptureErreur):
            lire(google("savon"), "google", "savon")


class TestFusion(unittest.TestCase):
    def test_priorite_google_bing_brave_et_doublons(self):
        liste = fusionner([
            ("brave", "q1", 1, "https://seul-brave.fr/"),
            ("brave", "q1", 2, "https://a.fr/"),
            ("bing", "q1", 1, "https://seul-bing.fr/"),
            ("bing", "q1", 2, "https://www.b.fr/x"),
            ("google", "q1", 9, "https://b.fr/y"),
            ("google", "q1", 3, "https://docs.a.fr/"),
            ("google", "q2", 3, "https://c.fr/"),
            ("google", "q1", 4, "https://c.fr/2"),
            ("bing", "q2", 5, "https://x.myshopify.com/"),
            ("bing", "q2", 6, "https://y.myshopify.com/"),
        ])
        self.assertEqual(
            [(f["position"], f["site"], f["source"], f["rang"]) for f in liste],
            [
                (1, "c.fr", "google", 3),  # ex aequo avec a.fr, mais présent sur 2 requêtes
                (2, "a.fr", "google", 3),  # vu sous docs.a.fr sur Google : même site
                (3, "www.b.fr", "google", 9),  # 9e sur Google passe avant le 1er de Bing
                (4, "seul-bing.fr", "bing", 1),
                (5, "x.myshopify.com", "bing", 5),
                (6, "y.myshopify.com", "bing", 6),
                (7, "seul-brave.fr", "brave", 1),
            ],
        )
        self.assertEqual(liste[1]["autres_hotes"], "docs.a.fr")
        self.assertEqual((liste[2]["rang_google"], liste[2]["rang_bing"], liste[2]["rang_brave"]), (9, 2, ""))


class TestCommande(unittest.TestCase):
    def setUp(self):
        temporaire = tempfile.TemporaryDirectory()
        self.addCleanup(temporaire.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temporaire.name)

    def lancer(self, *arguments, cle="", apify_cle=""):
        with (mock.patch.dict(os.environ, {"BRAVE_API_KEY": cle, "APIFY_TOKEN": apify_cle}),
              contextlib.redirect_stdout(io.StringIO()) as sortie,
              contextlib.redirect_stderr(io.StringIO()) as erreurs):
            code = cli.main(list(arguments))
        return code, sortie.getvalue(), erreurs.getvalue()

    def test_parcours_complet(self):
        _, affiche, _ = self.lancer("preparer", "--client", "moi.fr", "--requetes", "savon argan")
        self.assertIn("google_1.html  <-  https://www.google.com/search?q=savon+argan&hl=fr&gl=fr", affiche)
        dossier = Path("data/recherche/moi.fr")
        (dossier / "google_1.html").write_bytes(
            google("savon argan", "https://a.fr/", "https://www.moi.fr/", "https://fr.wikipedia.org/w"))

        reponse = mock.Mock()
        reponse.json.return_value = {"web": {"results": [{"url": "https://c.fr/", "title": "jamais écrit"}]}}
        with mock.patch.object(brave.requests, "get", return_value=reponse) as appel:
            code, _, erreurs = self.lancer("fusionner", "--client", "moi.fr", cle="secrète")
        self.assertEqual(code, 0)
        self.assertIn("Manque : bing_1.html", erreurs)
        self.assertEqual(appel.call_args.kwargs["headers"]["X-Subscription-Token"], "secrète")

        chemin = Path("data/resultats_moi.fr.csv")
        contenu = chemin.read_text(encoding="utf-8")
        self.assertNotIn("secrète", contenu)
        self.assertNotIn("jamais écrit", contenu)
        lignes = list(csv.DictReader(io.StringIO(contenu)))
        self.assertEqual([(l["site"], l["cercle"]) for l in lignes], [
            ("a.fr", ""), ("www.moi.fr", "site client"), ("fr.wikipedia.org", "plateforme"), ("c.fr", ""),
        ])

        # Le cercle rempli à la main survit à une nouvelle fusion, même sans Brave.
        chemin.write_text(contenu.replace("1,a.fr,,", "1,a.fr,niche,"), encoding="utf-8")
        _, _, erreurs = self.lancer("fusionner", "--client", "moi.fr")
        self.assertIn("BRAVE_API_KEY absente", erreurs)
        with chemin.open(encoding="utf-8") as fichier:
            self.assertEqual(next(csv.DictReader(fichier))["cercle"], "niche")

    def test_google_et_bing_par_apify(self):
        self.lancer("preparer", "--client", "moi.fr", "--requetes", "savon argan")
        dossier = Path("data/recherche/moi.fr")
        # Une capture présente est ignorée quand Apify répond.
        (dossier / "google_1.html").write_bytes(google("savon argan", "https://capture.fr/"))

        def element(*urls):
            return [{"searchQuery": {"term": "Savon  argan", "page": 1},
                     "paidResults": [{"url": "https://pub.fr/"}],
                     "organicResults": [{"url": u, "type": "organic", "position": i}
                                        for i, u in enumerate(urls, 1)]
                                       + [{"url": "https://encart.fr/", "type": "product"}]}]

        def repondre(adresse, **options):
            reponse = mock.Mock()
            reponse.json.return_value = (element("https://a.fr/", "https://www.moi.fr/")
                                         if "google" in adresse else element("https://b.fr/"))
            return reponse

        with mock.patch.object(apify.requests, "post", side_effect=repondre) as appel:
            code, _, _ = self.lancer("fusionner", "--client", "moi.fr", "--sans-brave",
                                     apify_cle="jeton")
        self.assertEqual(code, 0)
        entrees = {a.args[0].split("/acts/")[1].split("/")[0]: a.kwargs for a in appel.call_args_list}
        self.assertEqual(set(entrees), {"apify~google-search-scraper", "tri_angle~bing-search-scraper"})
        self.assertEqual(entrees["apify~google-search-scraper"]["headers"]["Authorization"], "Bearer jeton")
        self.assertEqual(entrees["apify~google-search-scraper"]["json"]["countryCode"], "fr")
        self.assertEqual(entrees["tri_angle~bing-search-scraper"]["json"]["marketCode"], "fr-FR")
        self.assertTrue((dossier / "apify_google.json").exists())

        contenu = Path("data/resultats_moi.fr.csv").read_text(encoding="utf-8")
        self.assertNotIn("jeton", contenu)
        lignes = list(csv.DictReader(io.StringIO(contenu)))
        self.assertEqual([(l["site"], l["source"], l["rang"]) for l in lignes], [
            ("a.fr", "google", "1"), ("www.moi.fr", "google", "2"), ("b.fr", "bing", "1"),
        ])

    def test_apify_en_echec_repli_sur_les_captures(self):
        self.lancer("preparer", "--client", "moi.fr", "--requetes", "savon argan")
        (Path("data/recherche/moi.fr") / "google_1.html").write_bytes(
            google("savon argan", "https://capture.fr/"))
        refus = mock.Mock(status_code=401)
        reponse = mock.Mock()
        reponse.raise_for_status.side_effect = apify.requests.HTTPError(response=refus)
        with mock.patch.object(apify.requests, "post", return_value=reponse):
            code, _, erreurs = self.lancer("fusionner", "--client", "moi.fr", "--sans-brave",
                                           apify_cle="mauvais")
        self.assertEqual(code, 0)
        self.assertIn("Apify non pris en compte : google : HTTP 401", erreurs)
        self.assertIn("Manque : bing_1.html", erreurs)
        contenu = Path("data/resultats_moi.fr.csv").read_text(encoding="utf-8")
        self.assertIn("capture.fr", contenu)


if __name__ == "__main__":
    unittest.main()
