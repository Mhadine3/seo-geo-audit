# SEO/GEO Audit — Analyse concurrentielle de sites web

Pipeline Python d'analyse concurrentielle de sites web — e-commerce, services, SaaS, éditorial, vitrines locales : collecte des pages publiques, comptages, extraction de mots-clés (TF-IDF), classification des types de pages par un modèle de machine learning, regroupement des concurrents (clustering), et génération d'un rapport détaillé — mots-clés manquants, forces et faiblesses des concurrents de première page Google/Bing, propositions SEO/GEO concrètes.

Le rapport est généré **depuis les tableaux du pipeline** : aucun chiffre n'apparaît dans le rapport s'il n'est pas dans les données collectées. Le modèle de langage ne sert qu'à la rédaction, jamais au calcul.

## Matrice de couverture

Le pipeline est validé genre de site par genre de site : voir [matrice-couverture.md](matrice-couverture.md). Un genre n'est marqué « Validé » que lorsque le pipeline complet tourne dessus sans correction manuelle de structure. Le protocole couvre plusieurs niches et trois niveaux de visibilité (faible, moyen, fort), qualifiés uniquement par des signaux publics observables.

## Méthode et limites

- Pages publiques uniquement, `robots.txt` respecté, cadence de collecte limitée.
- Site de 1 000 URLs ou moins : collecté en entier. Au-delà, échantillon stratifié par section d'URL, le même pour le client et les concurrents ([`src/collecte/echantillon.py`](src/collecte/echantillon.py)) : au plus 200 URLs par section (`--par-section`), rangs ⌊i·N/200⌋ répartis sur toute la section, petites sections entières, sans hasard. Effectifs total et échantillonné par section écrits dans `sections_<site>.csv`. Concurrents collectés en parallèle, au moins 1 s (ou le Crawl-delay) entre deux requêtes vers un même domaine. Une page de vérification anti-robot, même en HTTP 200, arrête la collecte du site, marqué « bloqué par le site ».
- Concurrents : première page Google et Bing obtenue par l'API Apify (acteurs `apify/google-search-scraper` et `tri_angle/bing-search-scraper`, clé dans la variable `APIFY_TOKEN`, définie dans l'environnement ou dans un fichier `.env` ignoré par Git, jamais écrite dans le code) ; sans clé, ou avec `fusionner --captures`, lecture de pages enregistrées à la main. Brave par son API officielle si `BRAVE_API_KEY` est définie. Seuls l'adresse et le rang des résultats naturels sont utilisés.
- Signaux publiquement observables uniquement : le rapport ne contient aucune estimation de trafic ou de ventes des concurrents.
- Deux modèles : un classifieur de type de page (6 types, voir ci-dessous) et un clustering des archétypes concurrents (non supervisé, qualité évaluée par silhouette/cohérence, jamais par une « accuracy »).

## Classifieur de type de page

Six types, définis dans [`src/modeles/regles.py`](src/modeles/regles.py) : **produit**, **catégorie**, **éditorial**, **accueil**, **service**, **autre**. Une règle fixe décide quand elle s'applique (URL et compteurs de la page) ; sinon, un modèle TF-IDF + régression logistique classe la page d'après son texte seul. L'accueil est reconnu par son URL uniquement.

Un modèle par langue : les règles sont communes, et quand aucune ne décide, un routeur de langue ([`src/modeles/langue.py`](src/modeles/langue.py), py3langid, hors ligne) envoie la page au modèle anglais ou au modèle français. Texte de moins de 30 mots : langue majoritaire du site ; langue sans modèle : modèle anglais. Réglages des deux modèles fixés d'avance, sans recherche : C = 1, min_df = 5, poids de classes équilibrés.

Évaluation sur le lot de test du corpus public WCXB (Murrough Foley, CC-BY-4.0), contre les types annotés par les auteurs du corpus, sans domaine commun avec l'entraînement :

- **Accuracy hors accueil : 392/480 (81,7 %)**, routeur actif (aucune page du test WCXB n'est envoyée au modèle français). L'accueil est exclu de ce chiffre : il n'est pas annoté dans WCXB, la référence et la règle y sont toutes deux l'URL racine, donc justes par construction.
- Le corpus WCXB est quasi uniquement en anglais.
- Modèle français : entraîné sur `data/corpus_fr.csv` (deux sites, étiquettes issues de la structure d'URL des sites et de pages nommées). Test réservé de 16 pages : **13/16**, éditorial 9/12, autre 4/4. Ces 16 pages viennent d'un site présent dans l'entraînement : le score est probablement optimiste.

Le rapport complet (matrice de confusion, résultats par type) est écrit dans `data/evaluation_type_page.md` (anglais) et `data/evaluation_type_page_fr.md` (français) à chaque entraînement.

## Installation et réentraînement du modèle

Le corpus et le modèle ne sont **pas versionnés** : le dossier `data/` est ignoré par Git (seul `data/.gitkeep` est suivi). Après un clone, il faut les reconstruire :

```bash
pip install -r requirements.txt
python -m src.modeles corpus      # télécharge WCXB (git requis) → data/corpus_wcxb.csv
python -m src.modeles entrainer   # entraîne, évalue → data/modele_type_page.joblib, data/evaluation_type_page.md
python -m src.modeles entrainer --langue fr --corpus data/corpus_fr.csv   # → data/modele_type_page_fr.joblib
```

La version du corpus est figée par son commit : le même corpus est reconstruit sur n'importe quelle machine ; deux entraînements successifs sur le même corpus, même machine, ont donné un fichier modèle identique octet pour octet. Le corpus français n'est pas reconstruit par une commande du dépôt. Le modèle enregistre la version de scikit-learn utilisée ; si elle change, `python -m src.modeles predire` refuse de le charger et il faut relancer `entrainer`.

## État

En construction — décembre 2026. Projet personnel de Mouad Hadine ; il deviendra à terme un module de Flowshop Labs.

Identité visuelle : charte MH « Graphite & Bleu Pétrole » (conservée en interne).
