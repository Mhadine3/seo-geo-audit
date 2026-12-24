"""TF-IDF vérifié sur un mini-corpus fixe, contre un calcul refait à la main."""

import math
import unittest

from src.extraction import ConfigTfidf, calculer_tfidf, charger_stopwords

CORPUS = {
    "a": "L'huile d'argan et le savon",
    "b": "Le savon noir",
    "c": "Une crème, une crème",
}
FR = ConfigTfidf(langues=("fr",))


class TestTfidf(unittest.TestCase):
    def test_termes_occurrences_et_scores(self):
        tableau = calculer_tfidf(CORPUS, FR)

        # 3 pages. idf = ln((1 + 3) / (1 + df)) + 1
        rare = math.log(4 / 2) + 1  # terme présent dans 1 page
        commun = math.log(4 / 3) + 1  # « savon » : présent dans 2 pages
        norme_a = math.sqrt(4 * rare**2 + commun**2)
        norme_b = math.sqrt(2 * rare**2 + commun**2)
        norme_c = math.sqrt((2 * rare) ** 2 + rare**2)
        attendu = {
            ("a", "huile"): (1, rare / norme_a),
            ("a", "argan"): (1, rare / norme_a),
            ("a", "huile argan"): (1, rare / norme_a),
            ("a", "argan savon"): (1, rare / norme_a),
            ("a", "savon"): (1, commun / norme_a),
            ("b", "savon"): (1, commun / norme_b),
            ("b", "noir"): (1, rare / norme_b),
            ("b", "savon noir"): (1, rare / norme_b),
            ("c", "crème"): (2, 2 * rare / norme_c),
            ("c", "crème crème"): (1, rare / norme_c),
        }
        obtenu = {(t.page, t.terme): (t.occurrences, t.tfidf) for t in tableau.itertuples()}
        self.assertEqual(obtenu.keys(), attendu.keys())
        for cle, (occurrences, score) in attendu.items():
            self.assertEqual(obtenu[cle][0], occurrences, cle)
            self.assertAlmostEqual(obtenu[cle][1], score, places=12, msg=str(cle))

    def test_langues_separees_et_configurables(self):
        textes = {"p": "the savon avec soap"}

        def unigrammes(**options):
            config = ConfigTfidf(ngrammes=(1, 1), **options)
            return set(calculer_tfidf(textes, config)["terme"])

        self.assertEqual(unigrammes(langues=("fr",)), {"the", "savon", "soap"})
        self.assertEqual(unigrammes(langues=("en",)), {"savon", "avec", "soap"})
        self.assertEqual(unigrammes(langues=("fr", "en")), {"savon", "soap"})
        self.assertEqual(
            unigrammes(langues=(), stopwords_supplementaires=frozenset({"Savon"})),
            {"the", "avec", "soap"},
        )
        with self.assertRaises(ValueError):
            charger_stopwords("xx")

    def test_corpus_sans_terme(self):
        self.assertTrue(calculer_tfidf({}).empty)
        self.assertTrue(calculer_tfidf({"p": "le la les"}, FR).empty)


if __name__ == "__main__":
    unittest.main()
