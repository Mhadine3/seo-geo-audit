"""Mots-clés par section sur un mini-corpus dont le résultat se calcule à la main."""

import contextlib
import csv
import io
import math
import re
import tempfile
import unittest
from pathlib import Path

from src.extraction.__main__ import main

# 4 pages analysées (dont une vide) et une page en erreur, à ne compter nulle part.
CONTENU = [
    ["url", "section", "mots", "texte"],
    ["x/p/1", "/p/", "4", "Savon noir | savon doux true null"],
    ["x/p/2", "/p/", "2", "Le savon noir"],
    ["x/b/1", "/b/", "4", "Argile douce. Savon 50"],
    ["x/b/2", "/b/", "0", ""],
    ["x/b/3", "/b/", "", ""],
]


class TestMotsCles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as dossier:
            contenu = Path(dossier, "contenu_x.com.csv")
            with contenu.open("w", encoding="utf-8", newline="") as fichier:
                csv.writer(fichier).writerows(CONTENU)
            sortie = Path(dossier, "mots_cles_x.com.csv")
            with contextlib.redirect_stdout(io.StringIO()):
                cls.code = main(["--contenu", str(contenu), "--langues", "fr", "--sortie", str(sortie)])
            with sortie.open(encoding="utf-8", newline="") as fichier:
                cls.lignes = list(csv.DictReader(fichier))
            cls.resume = Path(dossier, "mots_cles_x.com.md").read_text(encoding="utf-8")

    def termes(self, section, type_terme):
        """[(terme, pages avec, pages section, pages avec site, pages site, occurrences)]"""
        return [
            (l["terme"], *(int(l[c]) for c in (
                "pages_avec_terme", "pages_section", "pages_avec_terme_site", "pages_site",
                "occurrences")))
            for l in self.lignes if (l["section"], l["type"]) == (section, type_terme)
        ]

    def test_effectifs_et_classement(self):
        self.assertEqual(self.code, 0)
        self.assertEqual(self.termes("/p/", "mot"), [
            ("savon", 2, 2, 3, 4, 3), ("noir", 2, 2, 2, 4, 2), ("doux", 1, 2, 1, 4, 1),
        ])
        # Ni « noir savon » (deux blocs) ni « douce savon » (deux phrases).
        self.assertEqual(self.termes("/p/", "bigramme"), [
            ("savon noir", 2, 2, 2, 4, 2), ("savon doux", 1, 2, 1, 4, 1),
        ])
        # La page vide compte dans le total, la page en erreur non ; « 50 » seul est écarté.
        self.assertEqual(self.termes("/b/", "mot"), [
            ("argile", 1, 2, 1, 4, 1), ("douce", 1, 2, 1, 4, 1), ("savon", 1, 2, 3, 4, 1),
        ])
        self.assertEqual(self.termes("(site entier)", "mot")[0], ("savon", 3, 4, 3, 4, 4))

    def test_tfidf_moyen(self):
        def idf(pages):
            return math.log((1 + 4) / (1 + pages)) + 1

        norme_1 = math.sqrt((2 * idf(3)) ** 2 + 2 * idf(2) ** 2 + 2 * idf(1) ** 2)
        norme_2 = math.sqrt(idf(3) ** 2 + 2 * idf(2) ** 2)
        attendu = (2 * idf(3) / norme_1 + idf(3) / norme_2) / 2
        savon = next(l for l in self.lignes if (l["section"], l["terme"]) == ("/p/", "savon"))
        self.assertAlmostEqual(float(savon["tfidf_moyen"]), attendu, places=5)

    def test_resume_jamais_de_pourcentage_sans_effectif(self):
        self.assertIn("| savon | 2/2 (100 %) | 3/4 (75 %) | 3 |", self.resume)
        self.assertIn("Pages analysées : 4, dont 1 sans texte visible", self.resume)
        self.assertIn("non-HTML) : 1", self.resume)
        self.assertEqual(self.resume.count("%"), len(re.findall(r"\d+/\d+ \(\d+ %\)", self.resume)))
        self.assertNotIn("%", ",".join(self.lignes[0]))


if __name__ == "__main__":
    unittest.main()
