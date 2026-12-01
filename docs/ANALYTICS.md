# Data Analytics — tableau de bord « CHARK Intelligence »

> ⚠️ **Données synthétiques.** Les 100 projets produits par `analytics/` sont **fictifs**
> (`source = "synthetic"`, `is_synthetic = true`). Aucune donnée réelle n'est utilisée. Seuls
> les projets envoyés par l'application via `POST /analytics/refresh` portent
> `source = "app"`, et leur `client_id` est pseudonymisé à l'import.

La couche Data Analytics (Python / Pandas) produit, pour le tableau de bord interne de
l'application hackathon-app, une table `projects_fact` (une ligne par projet) et les KPI du
contrat commun Data ↔ Tech.

## Régénérer

```bash
python -m analytics.generate_projects   # analytics/data/projects_raw.csv + events_raw.csv (graine 42)
python -m analytics.pipeline            # analytics/output/*.csv / *.json
python -m pytest -q tests/test_analytics.py
```

Aucun modèle d'IA ni base vectorielle n'est nécessaire. Deux exécutions donnent exactement
les mêmes fichiers (seul `generated_at` de `kpi_summary.json` change).

| Fichier | Contenu |
|---|---|
| `analytics/generate_projects.py` | génération des 100 projets et de leurs événements |
| `analytics/catalog.py` | catalogue (30 produits de `generate_dataset.py`) et règles de compatibilité |
| `analytics/pipeline.py` | nettoyer → joindre → contrôler → calculer → agréger → exporter ; `run_pipeline(live_projects)` |
| `analytics/data/projects_raw.csv`, `events_raw.csv` | données brutes synthétiques (volontairement imparfaites) |
| `analytics/output/projects_fact.csv` / `.json` | une ligne par projet, colonnes du contrat |
| `analytics/output/kpi_summary.json` | KPI globaux et par univers (sans filtre) |
| `analytics/output/quality_report.json` | nombre de projets par contrôle, global et par univers |
| `analytics/output/filter_cases.json` | KPI attendus pour 11 combinaisons de filtres (tests du tableau de bord) |

Dans `projects_fact.csv`, les booléens valent `true` / `false`, une valeur nulle est une
cellule vide et `data_quality_flags` est une liste JSON (`["invalid_date"]`).

## Données générées

- **Catalogue et clients** : ceux de `generate_dataset.py` (PR-001 à PR-030, univers
  Arôme / Fragrance ; clients CL-001 à CL-010). Les CSV de `data/raw/` ne sont pas modifiés.
- **100 projets** créés entre le 1er juin et le 22 novembre 2026. Chacun a un univers, une
  application, une famille demandée, éventuellement des allergènes exclus et des
  certifications exigées, un statut de l'application et 0 à 3 références proposées.
- **Événements** : confirmation de la recommandation, demande d'échantillon, avis sur la
  première version d'échantillon (décision + note sur 10), demande d'expert.
- **Cas injectés exprès** pour que les contrôles aient quelque chose à détecter :

| Cas | Nombre |
|---|---|
| Brief sans référence compatible (aucune proposition 4, allergène 3, certification 3, application 3, produit restreint 2) | 15 |
| Univers incohérent (application et références de l'autre univers) | 4 |
| Référence inconnue (`PR-099`, `FLV-299`, `FRG-199`) | 3 |
| Date impossible (30 février, 31 septembre, échantillon demandé avant la création) | 3 |
| Valeur manquante bloquante (date de création 2, univers 2, application 2, client 1) | 7 |
| Brief manquant (non bloquant) | 3 |
| Famille non précisée (autorisé par le contrat) | une dizaine |
| Doublons (2 copies exactes, 1 copie au format différent) ; 2 événements en double | 3 + 2 |
| Formats hétérogènes : dates ISO / décalage +02:00 / JJ/MM/AAAA, « Arôme », « AROME », espaces, séparateurs `,` `;` | — |

## Pipeline

1. **Nettoyer** : univers `Arôme → flavor`, `Fragrance → fragrance` ; dates en ISO 8601 UTC
   (`2026-07-03T14:05:00Z`, une date sans fuseau est lue en UTC) ; textes sans espaces
   superflus ; applications en minuscules ; famille avec majuscule initiale ; statuts
   normalisés ; références commerciales (`FLV-201`) converties en identifiants (`PR-001`) ;
   doublons supprimés (projets sur `project_id`, événements sur leur contenu).
2. **Joindre** : projets × produits (compatibilité de chaque référence proposée) × événements
   (premier événement de chaque type, premier avis d'échantillon).
3. **Contrôler** : `data_quality_flags` et `excluded_from_kpi` (voir plus bas).
4. **Calculer** les colonnes du contrat, ligne par ligne.
5. **Agréger** les KPI (global + par univers), avec filtres.
6. **Exporter** les fichiers de `analytics/output/`.

`run_pipeline(live_projects)` ajoute aux 100 projets synthétiques les projets de
l'application (même nettoyage, mêmes contrôles). Un `project_id` envoyé deux fois garde sa
dernière version ; un `project_id` déjà pris par un projet synthétique (`SYN-…`) est ignoré.

## Dictionnaire des données — `projects_fact`

| Colonne | Type | Définition | Source | Valeurs possibles |
|---|---|---|---|---|
| `project_id` | texte | identifiant du projet | projet | `SYN-001`…`SYN-100` (synthétique), identifiant de l'app |
| `source` | texte | origine de la ligne | pipeline | `synthetic`, `app` |
| `is_synthetic` | booléen | ligne fictive | pipeline | `true` pour `synthetic`, `false` pour `app` |
| `client_id` | texte | client | projet | `CL-001`…`CL-010` (synthétique) ; `APP-` + 10 caractères (pseudonyme SHA-256 pour l'app) ; null si manquant |
| `created_at` | texte ISO 8601 UTC | création du projet | projet | `AAAA-MM-JJTHH:MM:SSZ` ; null si manquante ou impossible |
| `universe` | texte | univers | projet | `flavor`, `fragrance` ; null si manquant ou inconnu |
| `application` | texte | usage visé (minuscules) | projet | ex. `yaourt`, `lessive`, `parfum fin` |
| `family_requested` | texte ou null | famille demandée | projet | familles du catalogue (`Fruité`, `Floral`…) ou null |
| `status` | texte | statut de l'application | projet | `draft`, `brief_validated`, `sample_preparing`, `shipped`, `testing`, `validated`, `ordered`, `expert_requested` |
| `brief` | texte | besoin exprimé | projet | texte libre ; null si manquant |
| `has_compatible_reference` | booléen | au moins une référence proposée respecte l'univers, l'application, les allergènes exclus, les certifications exigées et n'est pas au statut « restreint » | projet × produits | `true`, `false` |
| `unmet_reason` | texte ou null | raison principale quand `has_compatible_reference = false` | projet × produits | `no_match`, `allergen`, `certification`, `application`, `status` ; null si compatible |
| `recommendation_confirmed_at` | ISO ou null | confirmation explicite de la recommandation par le client | événements | date ou null |
| `sample_requested_at` | ISO ou null | première demande d'échantillon | événements | date ou null |
| `expert_requested` | booléen | assistance humaine demandée à un moment du projet | événements, statut | `true` si un événement « expert » existe ou si `status = expert_requested` |
| `time_to_sample_hours` | nombre ou null | `sample_requested_at − created_at`, en heures (2 décimales) | calculé | ≥ 0 ; null sans échantillon ou si la durée serait négative |
| `sample_feedback_decision` | texte ou null | avis sur la première version d'échantillon | événements | `validate`, `modify`, null |
| `sample_feedback_score` | entier ou null | note de cet avis | événements | 0 à 10, null |
| `data_quality_flags` | liste de textes | contrôles non passés | contrôles | voir ci-dessous ; `[]` si aucun |
| `excluded_from_kpi` | booléen | ligne exclue des KPI (erreur bloquante), mais exportée | contrôles | `true`, `false` |

**`unmet_reason`** : `no_match` si aucune référence n'a été proposée (ou, pour l'app, si
aucune raison n'est fournie). Sinon, c'est le premier contrôle non passé par la référence
la plus proche (celle qui en échoue le moins), dans l'ordre `application` (univers ou usage
non couvert), `allergen`, `certification`, `status` (produit restreint).

## Contrôles qualité (`data_quality_flags`)

| Contrôle | Détecte | Bloquant |
|---|---|---|
| `missing_value` | champ obligatoire vide (`project_id`, `client_id`, `created_at`, `universe`, `application`, `status`), brief vide, ou `has_compatible_reference` absent (app) | **oui** pour un champ obligatoire ; non pour le brief et `has_compatible_reference` |
| `unknown_reference` | référence proposée absente du catalogue | **oui** |
| `universe_mismatch` | application ou référence proposée de l'autre univers, ou univers renseigné mais inconnu | **oui** |
| `invalid_date` | date impossible ou illisible, ou confirmation / demande d'échantillon antérieure à la création | **oui** |
| `incompatible_allergen` | une référence proposée contient un allergène exclu par le brief | non (explique `unmet_reason`) |
| `incompatible_certification` | une référence proposée n'a pas une certification exigée | non |
| `incompatible_application` | une référence proposée (même univers) ne couvre pas l'application | non |

Une ligne avec au moins un contrôle bloquant a `excluded_from_kpi = true` : elle reste dans
les exports avec ses flags mais ne compte dans aucun KPI. `quality_report.json` donne le
nombre de projets par contrôle, global (`by_flag`) et par univers (`by_flag_and_universe`,
clé `unknown` si l'univers est nul), ainsi que les doublons supprimés.

## KPI — formules exactes

Calculés sur les lignes **non exclues**, **après filtres**. Un taux est arrondi à 4
décimales ; **un taux dont le dénominateur vaut 0 renvoie `null`, jamais 0**.

| KPI | Formule |
|---|---|
| `projects` | nombre de projets (projets initiés) |
| `north_star` | projets avec `recommendation_confirmed_at` non nul **et** `sample_requested_at` non nul **et** `recommendation_confirmed_at ≤ sample_requested_at` **et** `expert_requested = false`, ÷ `projects` |
| `proposal_to_sample` | projets avec `sample_requested_at` non nul ÷ projets avec `has_compatible_reference = true` |
| `median_time_to_sample_hours` | médiane de `time_to_sample_hours` (valeurs non nulles), 2 décimales ; null si aucune |
| `no_compatible_reference_rate` | projets avec `has_compatible_reference = false` ÷ `projects` |
| `sample_validation_rate` | projets avec `sample_feedback_decision = "validate"` ÷ projets avec un avis (`sample_feedback_decision` non nul). KPI distinct de la North Star |
| `funnel` | étapes cumulatives : `initiated` (tous) → `compatible_reference` (référence compatible) → `recommendation_confirmed` (+ recommandation confirmée) → `sample_requested` (+ échantillon demandé) → `sample_validated` (+ avis `validate`) |
| `unmet_heatmap` | nombre de projets sans référence compatible par `application` × `family_requested`, **séparé par univers** : `{"flavor": [...], "fragrance": [...]}` |
| `families_requested` | nombre de projets par `family_requested`, **séparé par univers** (famille null comptée à part) |

Structure de `kpi` : `{"filters": {...}, "global": {KPI}, "by_universe": {"flavor": {KPI}, "fragrance": {KPI}}}`.
Les arômes et les parfums ne sont jamais agrégés ensemble dans `unmet_heatmap`,
`families_requested` et `by_universe` ; seul `global` additionne les deux univers pour les
taux et le funnel.

### Filtres

| Filtre | Clé | Exemple | Règle |
|---|---|---|---|
| Période | `period` | `{"start": "2026-06-01", "end": "2026-08-31"}` | sur `created_at`, bornes incluses (jours UTC) |
| Univers | `universe` | `"flavor"` | valeur ou liste |
| Application | `application` | `"yaourt"` | valeur ou liste |
| Famille | `family` | `"Gourmand"` | sur `family_requested`, valeur ou liste |
| Statut | `status` | `["validated", "ordered"]` | valeur ou liste |

`filter_cases.json` contient 11 combinaisons (dont 3 combinées et une sans résultat) avec
leurs KPI attendus. Le tableau de bord doit retrouver exactement ces valeurs en appliquant
les mêmes filtres à `projects_fact`.

## Résultats sur les 100 projets synthétiques

83 projets entrent dans les KPI (17 exclus par un contrôle bloquant).

| KPI | Global | Arômes (`flavor`) | Fragrances |
|---|---|---|---|
| Projets dans les KPI | 83 | 47 | 36 |
| North Star | 45,8 % | 51,1 % | 38,9 % |
| Proposition → échantillon | 80,9 % | 81,6 % | 80,0 % |
| Délai médian jusqu'à l'échantillon | 87,8 h | 89,6 h | 82,3 h |
| Sans référence compatible | 18,1 % | 19,1 % | 16,7 % |
| Validation de l'échantillon (1re version) | 55,2 % | 73,3 % | 35,7 % |

| Funnel | Global | Arômes | Fragrances |
|---|---|---|---|
| Initiés | 83 | 47 | 36 |
| Référence compatible | 68 | 38 | 30 |
| Recommandation confirmée | 53 | 30 | 23 |
| Échantillon demandé | 47 | 28 | 19 |
| Échantillon validé | 13 | 8 | 5 |

Contrôles (nombre de projets) : `missing_value` 10, `universe_mismatch` 4,
`unknown_reference` 3, `invalid_date` 3, `incompatible_allergen` 6,
`incompatible_certification` 10, `incompatible_application` 53 ; 3 doublons de projets et 2
d'événements supprimés.

## API

| Méthode | Route | Rôle |
|---|---|---|
| `POST` | `/analytics/refresh` | recalcule à partir des 100 projets synthétiques + `{"live_projects": [...]}` (facultatif) ; garde le résultat en mémoire, n'écrit rien sur disque |
| `GET` | `/analytics/snapshot` | dernier résultat calculé (calcul sur les seuls projets synthétiques si aucun) |

Réponse : `{"generated_at", "projects": [... lignes du contrat ...], "kpi": {...}, "quality": {...}}`.
Format d'un projet de l'application : les colonnes du contrat (`project_id` obligatoire) ;
`source`, `is_synthetic`, `time_to_sample_hours`, `data_quality_flags` et
`excluded_from_kpi` sont recalculés par le pipeline. Détail : [`API.md`](API.md).

## Limites

- Les volumes sont petits (83 projets dans les KPI, une quarantaine par univers) : un projet
  pèse 1 à 2,5 points de pourcentage. Les KPI servent à démontrer le tableau de bord, pas à
  tirer des conclusions métier.
- Les répartitions (statuts, délais, taux) sont fixées par le générateur : elles ne reflètent
  pas une activité réelle.
- `incompatible_application` est fréquent car le générateur propose souvent, en plus de la
  bonne référence, des références voisines du même univers qui ne couvrent pas l'usage.
