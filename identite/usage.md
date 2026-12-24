# Kit d'identité — Analyse concurrentielle e-commerce

Charte appliquée : identité personnelle finale de Mouad HADINE, « Graphite & Bleu Pétrole »
(palette complète et logo source : `~/workspace/profile-upgrade/identite-finale/charte-mh.md`).

## Les fichiers et où ils vont

| Fichier | Destination |
|---|---|
| `tokens.css` | Variables CSS de référence. Le générateur de rapports l'utilise comme source des couleurs, typographies et espacements (le template HTML embarque sa propre copie en ligne pour rester autonome). |
| `rapport-template.html` | Modèle du rapport client généré par le pipeline. Le copier dans le module de génération de rapports du projet, puis remplacer les blocs `[À COMPLÉTER]` et les lignes d'exemple par les sorties réelles du pipeline. Fichier autonome : aucun lien externe, imprimable. |
| `readme-header.svg` | Bannière en tête du `README.md` du repo GitHub du projet : `![Analyse concurrentielle e-commerce](identite/readme-header.svg)` (adapter le chemin selon l'emplacement final). |
| `logo-mh.svg` / `logo-mh-inverse.svg` | Monogramme MH : version claire pour fonds clairs, version inversée pour fonds pétrole/foncés. Copies des fichiers de la charte — en cas de mise à jour du logo, modifier la source dans `identite-finale/` puis recopier. |

## Règles non négociables

- **Vermillon `#991B1B` = alertes et écarts négatifs uniquement**, à dose minimale : pastille « Manquant », écart négatif, barre critique. Jamais en fond large, jamais en titre.
- **Jamais un pourcentage sans l'effectif derrière** : toujours la forme « 42 pages sur 120 analysées », jamais « 35 % » seul.
- **Aucun chiffre inventé** : les tableaux et graphiques ne contiennent que des sorties du pipeline (comptages, scores du classifieur). Le rapport détecte des signaux publics observables ; il ne prétend ni trafic ni ventes des concurrents.
- **Impression noir et blanc sûre** : pétrole et texte sont quasi noirs, le vermillon reste visible en niveaux de gris, les pastilles se distinguent aussi par leur libellé.
- **Typographie** : Inter pour le texte, JetBrains Mono pour les chiffres et le code, chiffres tabulaires dans toutes les colonnes numériques.
- **Tableaux** : style « Carte douce teintée » uniquement — en-tête `#E7F0F2` en petites capitales pétrole, filets `#E5E7EB`, aucune bordure verticale, ligne clé en gras.
- **Ne pas confondre avec le thème Skills4Mind** (`#144E5E` / `#C35523`) : ce projet est un projet personnel, il porte l'identité MH, pas celle de l'entreprise de stage.
