# SEO/GEO Audit — Analyse concurrentielle de sites web

Pipeline Python d'analyse concurrentielle de sites web — e-commerce, services, SaaS, éditorial, vitrines locales : collecte des pages publiques, comptages, extraction de mots-clés (TF-IDF), classification des types de pages par un modèle de machine learning, regroupement des concurrents (clustering), et génération d'un rapport détaillé — mots-clés manquants, forces et faiblesses des concurrents de première page Google/Bing, propositions SEO/GEO concrètes.

Le rapport est généré **depuis les tableaux du pipeline** : aucun chiffre n'apparaît dans le rapport s'il n'est pas dans les données collectées. Le modèle de langage ne sert qu'à la rédaction, jamais au calcul.

## Matrice de couverture

Le pipeline est validé genre de site par genre de site : voir [matrice-couverture.md](matrice-couverture.md). Un genre n'est marqué « Validé » que lorsque le pipeline complet tourne dessus sans correction manuelle de structure. Le protocole couvre plusieurs niches et trois niveaux de visibilité (faible, moyen, fort), qualifiés uniquement par des signaux publics observables.

## Méthode et limites

- Pages publiques uniquement, `robots.txt` respecté, cadence de collecte limitée.
- Options de collecte (`python -m src.collecte`, `python -m src.collecte.pages`, `python -m src.concurrents`) :
  - `--langue` (défaut `fr`, `toutes` désactive le filtre) : seul le premier dossier de l'URL est lu ; sont gardées les URLs sans préfixe de langue, `/fr/` et `/fr-fr/` ; `/nl/`, `/en/`, `/be/` et `/fr-be/` (doublons par pays) sont exclues et comptées dans `langues_<site>.csv`. Le filtre passe avant le seuil des 1 000 URLs.
  - 429 : attente du `Retry-After` (secondes ou date HTTP), sinon 30, 60 puis 120 s ; trois relances au plus ; le délai du domaine double jusqu'à 8 s pour le reste de l'exécution, sans jamais passer sous son Crawl-delay ; un 429 qui persiste arrête le site (`non visitée (arrêt : 429 persistant)`). Valeurs de conception, non mesurées.
  - Ordre de visite réparti sur les sections : un site coupé en route donne des pages de toutes ses sections, pas seulement les premières du sitemap.
  - HTML conservé page par page (`html/` du dossier du site, ou `data/html_<site>/` pour `src.collecte`) avec l'index `html_<site>.csv` de tout l'échantillon (statut, erreur, fichier, date) ; `python -m src.collecte.rejouer --dossier <dossier du site>` refait `contenu_<site>.csv` sans aucune requête. `contenu_<site>.csv` porte la colonne `collecte_le`.
  - Découverte : les URLs des sitemaps, puis les liens de la page de départ qu'aucun sitemap ne liste (origine `liens de la page de départ` dans `inventaire_<site>.csv`) ; `http`/`https`, `www.` et la barre finale sont ignorés pour reconnaître une page déjà listée, et un lien avec paramètres est écarté si la même adresse sans paramètres est au sitemap. L'index `html_<site>.csv` est complété page après page ; une page archivée en « analyse impossible » est réanalysée au rejeu.
  - Après un rejeu, `contenu_<site>.csv` n'a plus les colonnes `type_*` : relancer `python -m src.modeles predire --contenu <fichier>`, ou garder le fichier d'origine avec `--sortie`.
  - `bilan.csv` porte `reponses_429` : nombre de réponses HTTP 429 reçues du domaine pendant l'exécution.
  - `src.concurrents --avec-client` : le client est collecté comme les concurrents, dans la même exécution. `--plan` : chiffre la collecte (robots.txt, page de départ, sitemaps) sans la faire et écrit `plan.csv`. Statut `partiel` : pages non visitées, ou sitemap déclaré non lu.
- Profils de plateforme (`src/plateformes/`, un fichier par plateforme dans `profils/` : Shopify, WooCommerce, PrestaShop, Oxatis, WordPress) : signatures de reconnaissance, gabarits (classe de `<body>` vers produit, catégorie, éditorial, information), motifs d'adresse et noms de sitemap, pièges connus. `python -m src.modeles familles --contenu …` lit le HTML archivé voisin (`html_<site>.csv`, `html/`), reconnaît la plateforme sur l'accueil et 5 pages réparties (une signature propre sur au moins la moitié des pages lues, sinon « inconnue », jamais devinée ; WooCommerce l'emporte sur WordPress), puis ajoute les colonnes `plateforme` et `gabarit` ; Chaque gabarit a une force (`force = "fort"` ou `"faible"` dans le profil, obligatoire). Un gabarit **fort** (il dit ce que la page contient : produit, catégorie, article, blog, contact, plan du site, recherche, panier) décide en premier ; un gabarit **faible** (`page`, `home`, `page-cms`, `page-index`, `template-page`, `template-index` : « page écrite à la main ») décide en dernier, juste avant « indéterminée ». Ordre : gabarit fort, sitemap nommé, règles et motifs, gabarit faible, indéterminée. `famille_source` vaut « gabarit » dans les deux cas. Plateforme inconnue ou archive absente : les familles sont celles d'avant les profils. Si un gabarit fort contredit la famille déclarée par le sitemap, le gabarit décide et la page est écrite dans `conflits_plateforme.csv` (dossier du site). Aucune requête réseau.
- Comparaison des mots-clés : `python -m src.comparaison --dossier data/concurrents/argasol.fr --client www.argasol.fr` écrit `comparaison.csv` (un `id` K0001… par mot-clé retenu, avec `niveau`, `theme`, `parent`, `repliee_dans`), `familles.csv` et `comparaison.md` (arbre thème, sujet, précision) dans le dossier ; calcul pur, sans réseau. Trois niveaux issus d'une seule extraction (`src/comparaison/expressions.py`) : thème (1 mot), sujet (2 mots pleins), précision (3 ou 4 mots pleins) ; mots de liaison acceptés à l'intérieur, autres mots vides, ponctuation, nombres et contenances coupent, « bio » est ignoré. Une page est « dédiée » si le mot-clé est dans son titre (nom de boutique retiré) ou son H1 ; chez un concurrent, une page de famille « information » n'est pas dédiée. Une « mention » ajoute le texte (aucune recherche de texte brut). Statuts : absent, sans page, faible, couvert, point fort ; seuils fixés d'avance : au moins 3 concurrents qui couvrent, moitié de la médiane de leur part de pages dédiées ; repli d'une expression dans un manque plus long qui garde au moins 80 % des pages dédiées des concurrents. Fichiers hors Git à relire : `data/marques_argasol.fr.csv`, `data/exclusions_argasol.fr.csv`.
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
- Modèle français : entraîné sur `data/corpus_fr.csv` (trois sites : argasol.fr, savon-artisanal.fr et www.seo.fr ; étiquettes issues de la structure d'URL des sites et de pages nommées). Test réservé de 16 pages : **13/16**, éditorial 9/12, autre 4/4. Ces 16 pages viennent d'un site présent dans l'entraînement : le score est probablement optimiste.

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
