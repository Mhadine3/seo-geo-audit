# SEO/GEO Audit — Analyse concurrentielle de sites web

Pipeline Python d'analyse concurrentielle de sites web — e-commerce, services, SaaS, éditorial, vitrines locales : collecte des pages publiques, comptages, extraction de mots-clés (TF-IDF), classification des types de pages par un modèle de machine learning, regroupement des concurrents (clustering), et génération d'un rapport détaillé — mots-clés manquants, forces et faiblesses des concurrents de première page Google/Bing, propositions SEO/GEO concrètes.

Le rapport est généré **depuis les tableaux du pipeline** : aucun chiffre n'apparaît dans le rapport s'il n'est pas dans les données collectées. Le modèle de langage ne sert qu'à la rédaction, jamais au calcul.

## Matrice de couverture

Le pipeline est validé genre de site par genre de site : voir [matrice-couverture.md](matrice-couverture.md). Un genre n'est marqué « Validé » que lorsque le pipeline complet tourne dessus sans correction manuelle de structure. Le protocole couvre plusieurs niches et trois niveaux de visibilité (faible, moyen, fort), qualifiés uniquement par des signaux publics observables.

## Méthode et limites

- Pages publiques uniquement, `robots.txt` respecté, cadence de collecte limitée.
- Signaux publiquement observables uniquement : le rapport ne contient aucune estimation de trafic ou de ventes des concurrents.
- Deux modèles : un classifieur de type de page (6 types, voir ci-dessous) et un clustering des archétypes concurrents (non supervisé, qualité évaluée par silhouette/cohérence, jamais par une « accuracy »).

## Classifieur de type de page

Six types, définis dans [`src/modeles/regles.py`](src/modeles/regles.py) : **produit**, **catégorie**, **éditorial**, **accueil**, **service**, **autre**. Une règle fixe décide quand elle s'applique (URL et compteurs de la page) ; sinon, un modèle TF-IDF + régression logistique classe la page d'après son texte seul. L'accueil est reconnu par son URL uniquement.

Évaluation sur le lot de test du corpus public WCXB (Murrough Foley, CC-BY-4.0), contre les types annotés par les auteurs du corpus, sans domaine commun avec l'entraînement :

- **Accuracy hors accueil : 388/480 (80,8 %)**. L'accueil est exclu de ce chiffre : il n'est pas annoté dans WCXB, la référence et la règle y sont toutes deux l'URL racine, donc justes par construction.
- Le corpus WCXB est quasi uniquement en anglais : **les performances sur des pages en français ne sont pas évaluées**.

Le rapport complet (matrice de confusion, résultats par type) est écrit dans `data/evaluation_type_page.md` à chaque entraînement.

## Installation et réentraînement du modèle

Le corpus et le modèle ne sont **pas versionnés** : le dossier `data/` est ignoré par Git (seul `data/.gitkeep` est suivi). Après un clone, il faut les reconstruire :

```bash
pip install -r requirements.txt
python -m src.modeles corpus      # télécharge WCXB (git requis) → data/corpus_wcxb.csv
python -m src.modeles entrainer   # entraîne, évalue → data/modele_type_page.joblib, data/evaluation_type_page.md
```

La version du corpus est figée par son commit : le même corpus est reconstruit sur n'importe quelle machine. Le modèle enregistre la version de scikit-learn utilisée ; si elle change, `python -m src.modeles predire` refuse de le charger et il faut relancer `entrainer`.

## État

En construction — décembre 2026. Projet personnel de Mouad Hadine ; il deviendra à terme un module de Flowshop Labs.

Identité visuelle : charte MH « Graphite & Bleu Pétrole » (conservée en interne).
