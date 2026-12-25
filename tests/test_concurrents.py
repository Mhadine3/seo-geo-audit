"""Orchestration vérifiée sur deux sites locaux : l'un répond, l'autre bloque."""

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

import joblib
import pandas as pd
import sklearn

from src.collecte import client as client_http
from src.collecte.client import ECHEC_LOCAL, ClientPoli
from src.collecte.decouverte import decouvrir
from src.concurrents.__main__ import lire_resultats, main, statut_echec
from src.modeles import __main__ as etape_4
from src.modeles.classifieur import _pipeline, textes


def servir(test, bloque):
    class Site(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            self.send_error(403)

        def do_GET(self):
            existe = self.path in ("/", "/a", "/b", "/c")
            statut = 403 if bloque else 200 if existe else 404
            liens = "".join(f'<a href="/{c}">{c}</a>' for c in "abc")
            corps = f"<title>t</title><h1>Savon</h1><p>savon noir {self.path[1:]}</p>{liens}{test.suffixe}".encode()
            self.send_response(statut)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            if statut == 200:
                self.wfile.write(corps)

        def log_message(self, *args):
            pass

    serveur = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    test.addCleanup(serveur.server_close)
    test.addCleanup(serveur.shutdown)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return f"127.0.0.1:{serveur.server_port}"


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
                  "--delai", "0", "--schema", "http", "--max-pages", "3"])
        with (self.dossier / "c" / "bilan.csv").open(encoding="utf-8") as f:
            premier, second = csv.DictReader(f)
        self.assertEqual((premier["statut"], premier["pages_analysees"]), ("bloqué par le site", "0"))
        self.assertIn("HTTP 403", premier["remarque"])
        self.assertEqual(second["statut"], "collecté")
        self.assertEqual(
            (second["pages_listees"], second["pages_retenues"], second["pages_analysees"]), ("4", "3", "3")
        )
        self.assertEqual(second["mots_median"], "7")  # H1 1 + savon noir 2 + lettre 1 + liens 3
        nom = ouvert.replace(":", "_")
        self.assertEqual(
            {p.name for p in (self.dossier / "c" / nom).iterdir()},
            {f"inventaire_{nom}.csv", f"contenu_{nom}.csv", f"mots_cles_{nom}.csv", f"mots_cles_{nom}.md"},
        )

        # Reprise d'un seul site, avec une page plus longue que la limite par défaut de csv.
        self.suffixe = "<p>" + "mot " * 40000 + "</p>"
        with (mock.patch.object(etape_4, "MODELE", self.dossier / "m.joblib"),
              contextlib.redirect_stdout(io.StringIO())):
            main(["--resultats", str(fichier), "--dossier", str(self.dossier / "c"), "--delai", "0",
                  "--schema", "http", "--max-pages", "1", "--sites", ouvert])
        with (self.dossier / "c" / "bilan.csv").open(encoding="utf-8") as f:
            garde, repris = csv.DictReader(f)
        self.assertEqual(garde, premier)
        self.assertEqual((repris["statut"], repris["pages_analysees"]), ("collecté", "1"))
        self.assertGreater(int(repris["mots_median"]), 40000)


if __name__ == "__main__":
    unittest.main()
