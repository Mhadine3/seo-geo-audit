# SEO/GEO Audit — Analyse concurrentielle de sites web

Pipeline Python d'analyse concurrentielle de sites web — e-commerce, services, SaaS, éditorial, vitrines locales : collecte des pages publiques, comptages, extraction de mots-clés (TF-IDF), classification des types de pages par un modèle de machine learning, regroupement des concurrents (clustering), et génération d'un rapport détaillé — mots-clés manquants, forces et faiblesses des concurrents de première page Google/Bing, propositions SEO/GEO concrètes.

Le rapport est généré **depuis les tableaux du pipeline** : aucun chiffre n'apparaît dans le rapport s'il n'est pas dans les données collectées. Le modèle de langage ne sert qu'à la rédaction, jamais au calcul.

## Matrice de couverture

Le pipeline est validé genre de site par genre de site : voir [matrice-couverture.md](matrice-couverture.md). Un genre n'est marqué « Validé » que lorsque le pipeline complet tourne dessus sans correction manuelle de structure. Le protocole couvre plusieurs niches et trois niveaux de visibilité (faible, moyen, fort), qualifiés uniquement par des signaux publics observables.

## Méthode et limites

- Pages publiques uniquement, `robots.txt` respecté, cadence de collecte limitée.
- Signaux publiquement observables uniquement : le rapport ne contient aucune estimation de trafic ou de ventes des concurrents.
- Deux modèles : un classifieur de type de page (produit / catégorie / éditorial / accueil — précision mesurée sur un split propre) et un clustering des archétypes concurrents (non supervisé, qualité évaluée par silhouette/cohérence, jamais par une « accuracy »).

## État

En construction — décembre 2026. Projet personnel de Mouad Hadine ; il deviendra à terme un module de Flowshop Labs.

Identité visuelle : charte MH « Graphite & Bleu Pétrole » (conservée en interne).
