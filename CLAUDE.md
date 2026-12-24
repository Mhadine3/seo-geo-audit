# Règles du projet seo-geo-audit

Ces règles s'appliquent à tout le code, aux tests, aux données produites, au rapport et à la
documentation du projet.

## Chiffres

- **Aucun chiffre inventé.** Tout nombre affiché (dans le rapport, le README, un commentaire
  ou une réponse) vient des données collectées, des tableaux du pipeline ou des artefacts du
  modèle, et peut être retrouvé dans ces fichiers. Un chiffre qu'on ne peut pas vérifier n'est
  pas écrit : on dit qu'il manque.
- **Jamais un pourcentage sans son effectif.** Un pourcentage est toujours accompagné de son
  numérateur et de son dénominateur, par exemple « 30 sur 55 (55 %) », jamais « 55 % » seul.

## Calculs

- **Aucun modèle de langage dans les calculs.** Comptages, TF-IDF, classification, clustering,
  scores et classements sont déterministes ou issus des modèles de machine learning du projet.
  Un modèle de langage peut tout au plus rédiger à partir des tableaux, jamais produire ou
  modifier une valeur.

## Collecte

- **`robots.txt` respecté** avant chaque requête (voir `src/collecte/robots.py` et
  `src/collecte/client.py`), avec une cadence de collecte limitée.
- **Google et Bing ne sont jamais interrogés par un robot.** Leurs pages de résultats sont
  ouvertes et enregistrées à la main par une personne, puis lues hors ligne
  (`src/recherche/captures.py`). Aucun code ne doit envoyer de requête à Google ou Bing.

## Git

- **Commits au seul nom de Mouad Hadine** (compte Git configuré dans le dépôt). Aucune mention
  de Claude, aucune ligne `Co-Authored-By`, aucune signature d'outil dans les messages de
  commit ou de pull request.
