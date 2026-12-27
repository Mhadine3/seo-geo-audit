"""Comparaison des mots-clés (architecture 006) : statuts et limites, variantes, titres, poids, déterminisme."""

import contextlib
import csv
import io
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from src.comparaison import __main__ as cli
from src.comparaison.arbre import Entree, construire
from src.comparaison.comparer import Page, Site, comparer
from src.comparaison.expressions import Extracteur, niveau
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
        # 24 titres : « Maison X » en finit 23 (plus de la moitié) ; « Autre » en finit 1 sur 25 (4 %, sous 5 %)
        titres = ["Savon | Maison X", "Crème – Maison X", "Huile - Maison X", "Gel · Maison X"]
        titres += [f"Page {k} | Maison X" for k in range(20)] + ["Mon avis | Autre"]
        nets = nettoyer_titres(titres)
        self.assertEqual(nets[:4], ["Savon", "Crème", "Huile", "Gel"])
        self.assertEqual(nets[-1], "Mon avis | Autre")  # dernier segment à 1 titre sur 25 : conservé
        # « - » sans espaces ne sépare pas ; la moitié exacte suffit (2 sur 4)
        self.assertEqual(nettoyer_titres(["Eau-de-toilette", "Eau-de-toilette", "Rose"]), ["", "", "Rose"])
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
                                               "--marques", str(racine / "marques.csv"),
                                               "--exclusions", str(racine / "exclusions.csv")]), 0)
                sorties.append({n: (racine / n).read_bytes() for n in ("comparaison.csv", "familles.csv", "comparaison.md")})
            self.assertEqual(sorties[0], sorties[1])
            texte = (racine / "comparaison.csv").read_text(encoding="utf-8")
            self.assertIn("K0001", texte)
            self.assertEqual(texte.split("\n", 1)[0].split(",")[:10], [
                "id", "terme", "niveau", "statut", "concurrents_couvrants", "concurrents_total",
                "mediane_part_dediees", "theme", "parent", "repliee_dans"])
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


def entree(cle, statut="absent", couvrants=3, pages=10, forme=None):
    return Entree(cle, forme or cle, statut, couvrants, Fraction(1, 10), pages)


class TestNiveaux(unittest.TestCase):
    """Amendement 006 du 27/12/2026 : trois niveaux, repli, arbre."""

    def test_meme_expression_quelle_que_soit_l_ecriture(self):
        extracteur = Extracteur()
        for texte in ("huile d'argan bio", "huile bio d'argan", "huile d'argan", "Huile biologique d'Argan"):
            self.assertEqual(extracteur.termes(texte)["huile argan"], {"huile d'argan"}, texte)
        self.assertEqual(set(extracteur.termes("huile d'argan bio")), {"huile", "argan", "huile argan"})  # « bio » n'est pas un mot-clé
        # les trois niveaux sont présents, avec leur forme affichée complète (mots de liaison compris)
        trouves = extracteur.termes("cube de savon de Marseille")
        self.assertEqual(
            sorted((niveau(len(c.split())), min(f)) for c, f in trouves.items() if "savon" in c.split() and "cube" in c.split()),
            [("précision", "cube de savon de marseille"), ("sujet", "cube de savon")])
        self.assertEqual({niveau(len(c.split())) for c in trouves}, {"thème", "sujet", "précision"})
        self.assertEqual(max(len(c.split()) for c in extracteur.termes("a1 savon doux bio pour peau fine rose")), 4)

    def test_les_mots_vides_et_les_signes_coupent(self):
        extracteur = Extracteur()
        for texte, interdit in [
            ("beurre de karité sans parfum", "karite parfum"), ("savon et parfum", "savon parfum"),
            ("savon, parfum", "savon parfum"), ("savon (rose) parfum", "savon parfum"),
            ("savon - parfum", "savon parfum"), ("savon 500 ml parfum", "savon parfum"),
            ("savon 125g parfum", "savon parfum"), ("savon avec parfum", "savon parfum"),
            ("crème mains au lait", "creme main lait"),  # finit par « lait » : un morceau
            ("savon de savon", "savon savon"),  # répète un mot
        ]:
            self.assertNotIn(interdit, extracteur.termes(texte), texte)
        self.assertIn("karite", extracteur.termes("beurre de karité sans parfum"))
        self.assertNotIn("karite sans", extracteur.termes("beurre de karité sans parfum"))
        self.assertNotIn("sans", extracteur.termes("beurre de karité sans parfum"))
        self.assertIn("lait", extracteur.termes("crème mains au lait"))  # le mot seul reste un thème
        self.assertIn("porte savon", extracteur.termes("porte-savon"))  # un tiret sans espaces ne coupe pas

    def test_bio_ignore_partout_pages_dediees_et_mentions(self):
        concurrents = [Site(f"c{i}", [Page(f"https://c{i}/{k}", "Huile d'argan bio" if k == 0 else f"page {k}", "", FILLER, "produit")
                                      for k in range(10)]) for i in range(6)]
        client = Site("client", [Page("https://client/0", "autre", "", "notre huile bio d'argan", "produit")]
                      + [Page(f"https://client/{k}", f"page {k}", "", FILLER, "produit") for k in range(1, 10)])
        lignes = {l["terme"]: l for l in comparer(client, concurrents, AUCUNE_MARQUE).lignes}
        self.assertEqual(lignes["huile d'argan"]["statut"], SANS_PAGE)  # mention du client, aucune page dédiée
        self.assertEqual(lignes["huile d'argan"]["mentions:client"], 1)
        self.assertNotIn("bio", lignes)

    def test_signature_a_deux_variantes_retiree_un_sujet_au_milieu_reste(self):
        # cas argasol : deux signatures, aucune n'atteint la moitié des titres (12 et 8 sur 40)
        titres = [f"Produit {k} | Boutique artisanale Française" for k in range(12)]
        titres += [f"Produit {k} | Boutique artisanale Française BIO" for k in range(12, 20)]
        titres += ["Gel | Savon de Marseille | Boutique artisanale Française"]
        titres += [f"Rubrique {k}" for k in range(19)] + ["Solo"]
        nets = nettoyer_titres(titres)
        self.assertEqual(nets[0], "Produit 0")
        self.assertEqual(nets[12], "Produit 12")
        self.assertEqual(nets[20], "Gel | Savon de Marseille")  # le sujet du milieu reste, seule la signature part
        self.assertEqual(nets[-1], "Solo")  # un titre d'un seul segment garde son segment
        # deux passes : « BIO » part d'abord (10 titres sur 41) ; la signature n'en terminait qu'un seul (2,4 %)
        # et ne termine 11 titres qu'une fois « BIO » retiré
        deux = [f"Produit {k} | Signature | BIO" for k in range(10)] + ["Autre | Signature"]
        deux += [f"Rubrique {k}" for k in range(30)]
        nets2 = nettoyer_titres(deux)
        self.assertEqual((nets2[0], nets2[10]), ("Produit 0", "Autre"))
        # limite exacte des 5 % : 2 titres sur 40 retirés, 1 sur 40 gardé
        quarante = ["Rubrique %d" % k for k in range(36)] + ["Gel | Fin"] * 2 + ["Gel | Fin rare", "Gel | Fin"]
        quarante = ["Rubrique %d" % k for k in range(37)] + ["Gel | Fin", "Gel | Fin", "Rose | Fin rare"]
        self.assertEqual(nettoyer_titres(quarante)[-3:], ["Gel", "Gel", "Rose | Fin rare"])
        # un dernier segment qui contient un mot de marque est retiré même s'il est rare
        marques = (frozenset({"argasol"}), frozenset())
        self.assertEqual(nettoyer_titres(["Gel | Savon d'Argasol"] + ["Sans titre %d" % k for k in range(30)], marques)[0], "Gel")

    def test_page_legale_ignoree_chez_un_concurrent_comptee_chez_le_client(self):
        concurrents = [site(f"c{i}", 10, 1) for i in range(3)] + [site(f"c{i}", 10, 1, famille="information") for i in range(3, 6)]
        client = site("client", 10, 1, famille="information")
        l = ligne(client, concurrents)
        self.assertEqual((l["concurrents_couvrants"], l["dediees:client"]), (3, 1))
        self.assertEqual(l["pages:c4"], 10)  # le nombre de pages analysées ne change pas
        self.assertEqual(l["mentions:c4"], 1)  # une mention reste une mention
        self.assertEqual(l["dediees:c4"], 0)
        self.assertIsNone(ligne(site("client", 10, 0), [site(f"c{i}", 10, 1, famille="information") for i in range(6)]))

    def test_les_mots_cles_etudies_comptent_aussi_les_pages_legales(self):
        client = site("client", 10, 0)
        normal = comparer(client, [site(f"c{i}", 10, 1) for i in range(6)], AUCUNE_MARQUE)
        legal = comparer(client, [site(f"c{i}", 10, 1, famille="information") for i in range(6)], AUCUNE_MARQUE)
        self.assertEqual(legal.termes_etudies, normal.termes_etudies)  # même univers, statuts différents
        self.assertIn("zorglub", {l["terme"] for l in normal.lignes})
        self.assertNotIn("zorglub", {l["terme"] for l in legal.lignes})  # mais plus aucune page dédiée chez les concurrents

    def test_repli_juste_a_80_pour_cent_pas_en_dessous_jamais_un_mot_seul(self):
        court = entree("savon mural", pages=15)
        # 12 sur 15 = 80 % exactement : replié ; 11 sur 15 : non
        for pages, replie in ((12, True), (11, False)):
            arbre = construire([court, entree("porte savon mural", pages=pages), entree("savon", couvrants=6, pages=40),
                                entree("mural", couvrants=6, pages=15), entree("porte", couvrants=6, pages=15)])
            self.assertEqual("savon mural" in arbre.repli, replie, pages)
            self.assertNotIn("mural", arbre.repli)  # un mot seul n'est jamais replié
            self.assertNotIn("savon", arbre.repli)
        arbre = construire([court, entree("porte savon mural", pages=15), entree("mural", pages=15, couvrants=6)])
        self.assertEqual(arbre.repli["savon mural"].cle, "porte savon mural")
        self.assertNotIn("mural", arbre.repli)
        # le repli ne vaut que pour les manques : un « couvert » plus long ne replie rien
        arbre = construire([court, entree("porte savon mural", statut="couvert", pages=15)])
        self.assertEqual(arbre.repli, {})

    def test_arbre_precision_sous_son_sujet_sujet_sous_son_mot_le_moins_repandu(self):
        entrees = [
            entree("savon", statut="couvert", couvrants=6, pages=100), entree("marseille", couvrants=6, pages=20),
            entree("cube", statut="point fort", couvrants=2, pages=1),  # chez 2 concurrents seulement : pas un thème possible
            entree("savon marseille", pages=15), entree("cube savon marseille", pages=7),
            entree("cube savon marseille blanc", pages=3), entree("savon blanc", pages=9),
        ]
        arbre = construire(entrees)
        self.assertEqual(arbre.theme["savon marseille"].cle, "marseille")  # pas « savon », qui est partout
        self.assertEqual(arbre.parent["cube savon marseille"].cle, "savon marseille")
        self.assertEqual(arbre.parent["cube savon marseille blanc"].cle, "cube savon marseille")  # le plus long d'abord
        self.assertEqual(arbre.theme["cube savon marseille blanc"].cle, "marseille")
        self.assertEqual(arbre.theme["savon blanc"].cle, "savon")  # « blanc » n'est pas un thème : il reste « savon »
        # aucune expression perdue ni en double : chacune est repliée ou dans l'arbre, une seule fois
        vues = []
        def parcourir(e):
            vues.append(e.cle)
            for enfant in arbre.enfants.get(e.cle, []):
                parcourir(enfant)
        for theme in arbre.themes:
            for e in arbre.sous_theme[theme.cle]:
                parcourir(e)
        attendues = {e.cle for e in entrees if e.nb_mots >= 2 and e.cle not in arbre.repli}
        self.assertEqual(sorted(vues), sorted(attendues))
        self.assertEqual(len(vues), len(set(vues)))
        self.assertEqual(arbre.rangees, len(attendues))
        # mots seuls sans expression : « cube » (manque à 2 concurrents seulement) n'est pas un manque ; « marseille » a des expressions
        self.assertEqual([e.cle for e in arbre.a_verifier], [])
        self.assertEqual([e.cle for e in construire([entree("gommage", couvrants=4)]).a_verifier], ["gommage"])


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
    with (racine / "exclusions.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";"); w.writerow(["terme"]); w.writerow(["boutique en ligne"])


if __name__ == "__main__":
    unittest.main()
