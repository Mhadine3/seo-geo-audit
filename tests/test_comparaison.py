"""Comparaison des mots-clés (architecture 006) : statuts et limites, variantes, titres, poids, déterminisme."""

import contextlib
import csv
import io
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from src.comparaison import __main__ as cli
from src.comparaison.comparer import Page, Site, comparer
from src.comparaison.statuts import ABSENT, COUVERT, FAIBLE, NON_RETENU, POINT_FORT, SANS_PAGE, statut
from src.comparaison.termes import cle_terme, nettoyer_titres

AUCUNE_MARQUE = (frozenset(), frozenset())
FILLER = "alpha beta gamma delta"  # texte sans le mot-clé étudié


def site(nom, pages=10, dediees=0, mentions=0, mot="zorglub", mesure=True, famille="produit"):
    """`dediees` pages portent le mot dans leur titre, `mentions` seulement dans leur texte."""
    liste = []
    for i in range(pages):
        titre, texte = f"page {nom}{i}", FILLER
        if i < dediees:
            titre = f"{mot} {nom}{i}"
        elif i < dediees + mentions:
            texte = f"{FILLER} {mot} {FILLER}"
        liste.append(Page(f"https://{nom}.example/{i}", titre, "", texte, famille))
    return Site(nom, liste, mesure)


def ligne(client, concurrents, terme="zorglub"):
    lignes = {l["terme"]: l for l in comparer(client, concurrents, AUCUNE_MARQUE).lignes}
    return lignes.get(terme)


def six(couvrants, pages=10, dediees=1):
    return [site(f"c{i}", pages, dediees if i < couvrants else 0) for i in range(6)]


class TestStatuts(unittest.TestCase):
    def test_les_cinq_statuts_et_leurs_limites(self):  # test 1
        cas = [
            (site("client", 10, 0, 0), six(3), ABSENT),  # 3 sur 6 : limite exacte
            (site("client", 10, 0, 2), six(3), SANS_PAGE),
            (site("client", 10, 1, 0), six(3, dediees=4), FAIBLE),  # 1/10 < moitié de 4/10 = 2/10
            (site("client", 10, 2, 0), six(3, dediees=4), COUVERT),  # 2/10 = moitié exacte : couvert
            (site("client", 10, 3, 0), six(6, dediees=4), COUVERT),
            (site("client", 10, 2, 0), six(1), POINT_FORT),  # 2 pages dédiées, 1 concurrent
            (site("client", 10, 2, 0), six(2), None),  # non retenu : 2 concurrents couvrent
            (site("client", 10, 0, 0), six(2), None),  # 2 sur 6 : sous le seuil
            (site("client", 10, 1, 0), six(1), None),  # une seule page dédiée ne suffit pas
        ]
        for client, concurrents, attendu in cas:
            self.assertEqual((ligne(client, concurrents) or {}).get("statut"), attendu)
        _, couvrants, mediane = statut(0, 0, 10, [(1, 10)] * 3 + [(0, 10)] * 3)
        self.assertEqual((couvrants, mediane), (3, Fraction(1, 10)))

    def test_variantes_regroupees_et_pluriels_proteges(self):  # test 2
        self.assertEqual(cle_terme("savons"), cle_terme("savon"))
        self.assertEqual(cle_terme("ânesse"), cle_terme("anesse"))
        self.assertEqual(cle_terme("Savons au Lait d'Ânesse"), cle_terme("savons au lait d'anesse"))
        self.assertEqual(cle_terme("lait ânesse"), "lait anesse")
        self.assertEqual(cle_terme("bijoux"), "bijou")
        self.assertEqual((cle_terme("bas"), cle_terme("prix")), ("bas", "prix"))  # pas « ba », pas « pri »
        # singulier, pluriel et accent comptent comme un seul mot-clé, affiché sous sa forme la plus fréquente
        concurrents = [site(f"c{i}", 10, 0) for i in range(6)]
        for i, mot in enumerate(("savon", "savons", "savon")):
            concurrents[i] = site(f"c{i}", 10, 1, mot=mot)
        resultat = comparer(site("client", 10, 0, 0, mot="savon"), concurrents, AUCUNE_MARQUE)
        lignes = [l for l in resultat.lignes if l["terme"] in ("savon", "savons")]
        self.assertEqual([(l["terme"], l["concurrents_couvrants"]) for l in lignes], [("savon", 3)])

    def test_nom_de_la_boutique_retire_sans_toucher_un_titre_minoritaire(self):  # test 3
        titres = ["Savon | Maison X", "Crème – Maison X", "Huile - Maison X", "Gel · Maison X", "Mon avis | Autre"]
        self.assertEqual(nettoyer_titres(titres), ["Savon", "Crème", "Huile", "Gel", "Mon avis | Autre"])
        # « Autre » n'est dans que 1 titre sur 5 : conservé ; « - » sans espaces ne sépare pas
        self.assertEqual(nettoyer_titres(["Eau-de-toilette", "Eau-de-toilette", "Rose"]), ["", "", "Rose"])
        # la moitié exacte suffit (2 sur 4)
        self.assertEqual(nettoyer_titres(["A | Nom", "B | Nom", "C", "D"]), ["A", "B", "C", "D"])
        # et le nom de boutique ne devient pas un mot-clé
        pages = [Page(f"https://x/{i}", f"Page {i} | Boutiquenom", "", FILLER, "produit") for i in range(4)]
        resultat = comparer(Site("client", pages), [Site(f"c{i}", pages) for i in range(6)], AUCUNE_MARQUE)
        self.assertNotIn("boutiquenom", {l["terme"] for l in resultat.lignes})

    def test_petite_et_grande_boutique_meme_part_meme_poids(self):  # test 4
        # parts des couvrants : 1/10, 10/100, 100/1000 -> médiane 1/10 ; le client à 5/100 est à la moitié exacte
        concurrents = [site("petite", 10, 1), site("moyenne", 100, 10), site("grande", 1000, 100),
                       site("c3", 10, 0), site("c4", 10, 0), site("c5", 10, 0)]
        self.assertEqual(ligne(site("client", 100, 5, 0), concurrents)["statut"], COUVERT)
        self.assertEqual(ligne(site("client", 100, 4, 0), concurrents)["statut"], FAIBLE)
        # avec des effectifs bruts, la médiane serait 10 pages : le client serait « faible »
        self.assertEqual(statut(5, 0, 100, [(1, 10), (10, 100), (100, 1000)] + [(0, 10)] * 3)[0], COUVERT)

    def test_deux_executions_meme_fichier_octet_pour_octet(self):  # test 5
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            fabriquer(racine)
            sorties = []
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(["--dossier", str(racine), "--client", "client.fr",
                                               "--marques", str(racine / "marques.csv")]), 0)
                sorties.append({n: (racine / n).read_bytes() for n in ("comparaison.csv", "familles.csv", "comparaison.md")})
            self.assertEqual(sorties[0], sorties[1])
            texte = (racine / "comparaison.csv").read_text(encoding="utf-8")
            self.assertIn("K0001", texte)
            self.assertNotIn("marquex", texte)  # la marque est écartée

    def test_site_partiel_ne_compte_pas_dans_le_denominateur(self):  # test 6
        concurrents = six(3)
        concurrents[5] = site("c5", 10, 0, mesure=False)  # partiel : exclu
        resultat = comparer(site("client", 10, 0, 0), concurrents, AUCUNE_MARQUE)
        l = {x["terme"]: x for x in resultat.lignes}["zorglub"]
        self.assertEqual((l["concurrents_couvrants"], l["concurrents_total"]), (3, 5))
        self.assertNotIn("pages:c5", l)
        # un site couvrant mais partiel ne couvre pas : 2 sur 5 -> non retenu
        concurrents = six(3)
        concurrents[0] = site("c0", 10, 1, mesure=False)
        self.assertIsNone(ligne(site("client", 10, 0, 0), concurrents))


def fabriquer(racine):
    """Dossier minimal : un client, deux concurrents, un site partiel et une marque."""
    colonnes = ["url", "titre", "h1", "texte", "mots", "famille"]
    sites = {"client.fr": ["Crème marquex", "Crème", "Savon marquex"], "a.fr": ["Savon zorglub marquex", "Crème"],
             "b.fr": ["Savons zorglub", "Huile"], "c.fr": ["Huile", "Autre"]}
    bilan = [["niche", nom, "", "", "partiel" if nom == "c.fr" else "collecté"] for nom in sites if nom != "client.fr"]
    bilan.insert(0, ["site client", "client.fr", "", "", "collecté"])
    with (racine / "bilan.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["cercle", "site", "position", "source", "statut"]); w.writerows(bilan)
    for nom, titres in sites.items():
        (racine / nom).mkdir()
        with (racine / nom / f"contenu_{nom}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(colonnes)
            for i, titre in enumerate(titres):
                w.writerow([f"https://{nom}/{i}", titre, titre, f"{titre} texte d'exemple", "4", "produit"])
    with (racine / "marques.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";"); w.writerow(["site", "marque", "type", "terme"])
        w.writerow(["client.fr", "marquex", "mot", "marquex"])


if __name__ == "__main__":
    unittest.main()
