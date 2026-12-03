# Contrat d'API — pour l'intégration des interfaces


API FastAPI (`api.py`). Documentation interactive : `/docs` (Swagger) ; schéma
machine : [`docs/openapi.json`](openapi.json) (régénéré par `python export_openapi.py`).

**Règle de compatibilité** : on ne renomme ni ne supprime aucun champ ; les évolutions
ne font qu'**ajouter** des champs. Une interface qui ignore les champs inconnus continue
de fonctionner.

## Appeler l'API depuis une interface web

- **CORS** : toutes les origines sont autorisées par défaut (`CORS_ORIGINS="*"`). Pour
  restreindre : `CORS_ORIGINS="https://mon-front.app,http://localhost:5173"`.
- **Via ngrok (version gratuite)** : ajouter l'en-tête `ngrok-skip-browser-warning: true`
  à chaque requête, sinon ngrok renvoie une page d'avertissement HTML au lieu du JSON.
  L'URL publique change à chaque relance du tunnel : la mettre dans une variable de
  configuration du front, pas en dur.
- Les réponses sont en JSON UTF-8 ; les textes sont en français.

```js
const API_URL = import.meta.env.VITE_API_URL; // ex. https://xxxx.ngrok-free.dev
const res = await fetch(`${API_URL}/ask`, {
  method: "POST",
  headers: { "Content-Type": "application/json", "ngrok-skip-browser-warning": "true" },
  body: JSON.stringify({ question: "Où en est le projet de Lumina Laundry ?", domain: "all" }),
});
const data = await res.json(); // { question, domain, answer, model, sources: [...] }
```

## Routes

| Méthode | Route | Usage dans l'interface |
|---|---|---|
| `GET` | `/health` | état du service (indicateur « IA disponible ») |
| `POST` | `/ask` | assistant IA : réponse rédigée + sources |
| `POST` | `/search` | catalogue intelligent / recherche : documents pertinents sans réponse rédigée |
| `GET` | `/orders/{order_id}` | suivi de commande en temps réel |
| `GET` | `/demo/ping` | test de connectivité, aucune donnée métier |
| `GET` | `/evaluation` | résultats mesurés du modèle et comparaison V1 / V2, pour l'écran de démo |
| `POST` | `/analytics/refresh` | tableau de bord « CHARK Intelligence » : recalcule les KPI (100 projets synthétiques + projets de l'app) |
| `GET` | `/analytics/snapshot` | tableau de bord : dernier résultat calculé |

### `POST /ask` et `POST /search` — entrée

| Champ | Type | Obligatoire | Valeurs |
|---|---|---|---|
| `question` | string | oui | texte libre, au moins 1 caractère |
| `domain` | string | non (défaut `all`) | `fragrance`, `dairy_aroma` (arômes alimentaires) ou `all` |
| `top_k` | int | non (défaut 4) | 1 à 20 : nombre de sources |
| `history` | liste de `{role, content}` | non (défaut vide) | messages précédents de la conversation (`role` = `user` ou `assistant`, 20 au plus). Voir « Conversation » ci-dessous |
| `client_id` | string | non (défaut aucun) | client connecté, format `CL-` + 3 chiffres (`CL-001`) ; un autre format donne une erreur 422 |

Avec `domain` = `fragrance` ou `dairy_aroma`, les sources sont limitées à ce domaine plus
les contenus communs (`shared` : FAQ, clients, processus).

**Conversation (`history`).**
- Les messages du client (`role: "user"`) de `history`, puis la question, forment le **brief**. La recherche, la relance et le LLM portent sur ce brief, et la réponse le renvoie dans le champ `brief`.
- Exemple : `{"question": "pour un yaourt", "history": [{"role": "user", "content": "un arôme fraise"}]}` donne le brief « un arôme fraise pour un yaourt », avec FLV-204 Fraise des Bois en tête des sources.
- Un brief court (« un arôme fraise », « a strawberry flavour ») qui ne nomme pas de produit fini reçoit la question du produit fini, avec le nombre de références par famille.
- Si le client répond « autre » (« other », « andere ») à cette question, l'assistant lui demande **son produit précis**, avec les produits finis du catalogue hors familles principales : chips, sauce, smoothie, shampooing, parfum fin… La réponse « autre » n'entre pas dans le brief.
- Sans `history`, le brief est la question : le comportement est inchangé.

**Cloisonnement par client (`client_id`, API 2.1.0).**
- Les documents de type `client`, `project`, `sample` et `order` sont propres à un client. Avec `client_id`, ils ne sont gardés que si leur `metadata.client_id` est celui de la requête. Un document de ces types sans `client_id` est écarté.
- Les autres documents sont communs et ne changent pas : produits, matières premières, FAQ, base de connaissances.
- Le filtre s'applique **avant** `top_k` et avant le reclassement : les `top_k` sources renvoyées sont toutes autorisées.
- Il se combine avec `domain`.
- Un `client_id` inconnu (`CL-999`) n'est pas une erreur : aucun document propre à un client n'est renvoyé, pour ne pas révéler quels clients existent.
- Sur `/ask`, une question sur une commande (`ORD-…`, `CMD-…`) n'obtient son statut que si la commande appartient au client (colonne `client_id` de `data/raw/orders.csv`). Sinon, la réponse est exactement `Je ne trouve pas cette commande dans votre compte.` La phrase est la même pour une commande d'un autre client, une commande inexistante et une commande du prototype, pour ne pas révéler qu'une commande existe.
- **Sans `client_id`**, le comportement est strictement le même qu'avant, sur les deux routes.

Exemple : `POST /search` avec `{"question": "Où en est mon échantillon de shake mangue ?", "top_k": 3, "domain": "dairy_aroma", "client_id": "CL-002"}` renvoie `project_PJ-001` et `sample_SMP-003` (tous deux `client_id: "CL-002"`, NutriPeak Foods) puis la matière première commune `raw_material_RM-007`. Aucune source d'un autre client.

### `POST /ask` — sortie

Forme de la réponse (le texte de `answer` est illustratif : il dépend du modèle).

```json
{
  "question": "Quel est le statut de la commande ORD-2026-007 ?",
  "domain": "all",
  "answer": "La commande ORD-2026-007 de Northstar Beverages est expédiée depuis le 2026-11-10 ; livraison prévue le 2026-11-16.",
  "model": "qwen2.5:3b",
  "sources": [ { "...": "voir POST /search" } ]
}
```

Si l'information n'est pas dans les données, `answer` vaut exactement
`"Information non disponible dans les données fournies."` — l'interface peut détecter
cette phrase pour proposer de contacter un expert.

**Brief trop vague.** Une demande de recommandation qui ne cite aucun produit fini
(« Je cherche un arôme frais ») ne déclenche pas de proposition : `answer` est une question
de relance construite depuis le catalogue (`answer_source: "donnees"`, sans LLM), par exemple
« Pour vous proposer le bon arôme, à quel produit fini est-il destiné ? Par exemple : yaourt,
glace, shake protéiné… ». Si le domaine est `all` et que la question ne dit ni arôme ni
parfum, la relance propose les deux univers. Les questions qui citent une application, un
produit du catalogue ou une référence ne changent pas (`clarify.py`, `CLARIFY=0` pour
désactiver). Le format de la réponse est inchangé.

### `POST /search` — sortie (liste de sources)

Les valeurs de `score` et `rank_score` ci-dessous sont illustratives.

```json
[
  {
    "section": "Chapter 90: order_ORD-2026-007",
    "doc_id": "order_ORD-2026-007",
    "document_type": "order",
    "domain": "dairy_aroma",
    "text": "COMMANDE | ORD-2026-007 de Northstar Beverages (CL-004), issue du projet PJ-009 …",
    "score": 0.62,
    "metadata": {
      "source": "givaudan_data.txt", "record_type": "order", "doc_id": "order_ORD-2026-007",
      "order_id": "ORD-2026-007", "client_id": "CL-004", "client_name": "Northstar Beverages",
      "product_id": "PR-012", "reference": "FLV-212", "project_id": "PJ-009",
      "status": "Expédiée", "order_date": "2026-09-20", "delivery_date": "2026-11-16",
      "quantity_kg": 1200, "amount_eur": 95040.0
    },
    "rank_score": 1.22
  }
]
```

| Champ | Description |
|---|---|
| `doc_id` | identifiant stable du document : `product_PR-001`, `project_PJ-003`, `sample_SMP-007`, `order_ORD-2026-007`, `faq_tarifs`, `knowledge-FRG-002`… |
| `document_type` | `product`, `project`, `sample`, `order`, `client`, `raw_material`, `faq`, ou pour la base du chatbot `capability`, `process`, `policy` |
| `domain` | `fragrance`, `dairy_aroma` ou `shared` |
| `score` | similarité avec la question (0 à 1) |
| `metadata` | métadonnées métier du document, selon son type (voir ci-dessous) |
| `rank_score` | valeur utilisée pour l'ordre des sources (similarité + bonus du reclassement) ; absent si `RERANK=0` |

#### Métadonnées par type de document (`metadata`)

| `document_type` | Champs |
|---|---|
| `product` | `product_id`, `reference` (FLV-/FRG-), `name`, `family`, `intensity`, `naturalness`, `price_eur_kg`, `moq_kg`, `lead_time_days`, `status`, `universe` (`flavor`/`fragrance`), `applications` (applications du catalogue), `application_families` (familles de produit fini de l'application, voir ci-dessous) |
| `project` | `project_id`, `client_id`, `client_name`, `product_id`, `project_title`, `product_type`, `reference`, `stage`, `progress_pct`, `current_version`, `next_step_date` |
| `sample` | `sample_id`, `project_id`, `client_id`, `client_name`, `product_id`, `reference` (référence de départ du projet), `version`, `sent_date`, `decision`, `score_10` |
| `order` | `order_id`, `client_id`, `client_name`, `product_id`, `reference`, `project_id`, `status`, `order_date`, `delivery_date`, `quantity_kg`, `amount_eur` |
| `client` | `client_id`, `client_name`, `country`, `industry`, `segment` |
| `raw_material` | `raw_material_id`, `reference`, `name`, `origin` |
| `faq` | `faq_title` |
| base de connaissances du chatbot | `title`, `category`, `sub_category`, `application`, `tags` |

Tous les documents ont aussi `source`, `section`, `title`, `document_type`, `record_type`,
`doc_id` et `domain`. Un champ vide n'est pas renvoyé.

#### Familles de produit fini de l'application (`application_families`)

L'application propose au client quelques produits finis par univers (« Boisson protéinée »,
« Lessive ou entretien »…) ; notre catalogue en liste 52, plus précis. Le référentiel
[`data/reference/applications.json`](../data/reference/applications.json) rattache chaque
application du catalogue à la famille de l'application qui la couvre (mêmes règles que
`compatibility.ts` côté app, `app_applications.py` côté Data), avec les produits concernés ;
`sans_famille` liste les applications qu'aucune famille ne couvre encore (chips, sauce,
shampooing, parfum fin…). Il est régénéré par `python generate_dataset.py` et vérifié par les tests.

### `GET /orders/{order_id}` — sortie

Même format pour les commandes du prototype (`CMD-2026-xxx`) et du dataset (`ORD-2026-xxx`).
Insensible à la casse. `404` si la commande n'existe pas.

```json
{
  "order_id": "ORD-2026-007",
  "customer_reference": "CL-004",
  "domain": "dairy_aroma",
  "product_or_brief": "FLV-212 Citron Yuzu Zéro Sucre - Eau pétillante yuzu sans sucre",
  "quantity": "1200",
  "unit": "kg",
  "order_status": "Expédiée",
  "status_updated_at": "2026-11-10T09:00:00",
  "estimated_delivery_date": "2026-11-16",
  "tracking_message": "La commande a été expédiée. Expédiée le 2026-11-10 par transport routier frigorifique.",
  "next_action": "Suivre la livraison",
  "owner_team": "Logistics",
  "notes": "Données fictives de démonstration - ne pas utiliser comme données client."
}
```

Tous les champs sont des chaînes ; `estimated_delivery_date` peut être vide (commande
annulée, devis en attente). Statuts possibles : `Brouillon`, `Brief soumis`, `En validation`,
`Devis envoyé`, `En attente de confirmation`, `Confirmée`, `En préparation`,
`En production`, `Expédiée`, `Livrée`, `Annulée`.

### `GET /evaluation` — sortie

Résultats mesurés du modèle publié, lus dans `results/` (rien n'est recalculé à l'appel).
Les taux sont entre 0 et 1. `503` si les rapports d'évaluation sont absents.

```json
{
  "version": "V2.2",
  "modele": { "embeddings": "qwen3-embedding:4b", "llm": "qwen2.5:3b", "reclassement": true },
  "seuils": { "bon_document_top4": 0.9, "mrr": 0.75, "reponses_exactes": 0.8, "refus_corrects": 1.0, "latence_moyenne_s": 10.0 },
  "cas_de_reference": {
    "cas": 30, "bon_document_top4": 1.0, "mrr": 0.964, "reponses_exactes": 0.964,
    "refus_corrects": 1.0, "latence_moyenne_s": 21.569,
    "par_categorie": { "recommandation": { "n": 8, "hits": 8, "answers_ok": 8 } },
    "valide": { "hit_at_k": true, "mrr": true, "answer_accuracy": true, "refusal_accuracy": true, "latency_mean_s": false },
    "date": "2026-11-12 21:51"
  },
  "cas_inedits": { "cas": 10, "bon_document_top4": 1.0, "mrr": 0.944, "reponses_exactes": 0.778, "refus_corrects": 1.0 },
  "comparaison_v1_v2": {
    "documents_indexes": { "v1": 25, "v2": 123 },
    "documents_types": { "v1": 0.0, "v2": 1.0 },
    "documents_melanges": { "v1": 1.0, "v2": 0.0 },
    "couverture_30_cas": { "v1": 0.036, "v2": 1.0 },
    "bon_document_top4_30_cas": { "v1": 0.036, "v2": 0.893 },
    "reponses_exactes": { "v1": 0.071, "v2": 0.964 }
  },
  "mesure": "CPU GitHub Actions (sans GPU) ; protocole : docs/EVALUATION.md"
}
```

(Extrait : `par_categorie` contient les 5 catégories.) `comparaison_v1_v2` vient du rapport
avec les vrais modèles (`results/comparaison_v1_v2_modeles.json`) s'il existe, sinon du
rapport sans IA ; dans ce cas `reponses_exactes.v1` vaut `null`.
Idées d'affichage : jauge « 96 % de réponses exactes » avec le seuil de 80 %, badge
« 100 % de refus sur les questions pièges », barre V1 → V2 des réponses exactes (7 % → 96 %).

### `POST /analytics/refresh` et `GET /analytics/snapshot` — tableau de bord

Données **synthétiques** (100 projets `SYN-…`) fusionnées avec les projets réels envoyés par
l'application. Format d'échange **1.0**, celui de la proposition de l'équipe Tech
(`hackathon-app/docs/contrats/analytics-contrat.md`). Contrat complet (colonnes, formules
des KPI, contrôles, filtres) : [`ANALYTICS.md`](ANALYTICS.md). Le corps de `POST` est
facultatif ; rien n'est écrit sur disque, `GET /analytics/snapshot` renvoie le dernier
résultat.

```json
// Entrée (POST /analytics/refresh) : lignes de l'application uniquement (source = app)
{
  "contract_version": "1.0",
  "exported_at": "2026-11-30T14:02:00Z",
  "projects_fact": [ {
    "project_id": "0b6f3a52-8c1d-4e7a-9f20-000000000201", "source": "app", "is_synthetic": false,
    "client_id": "app-3f9c1a7e52b0", "created_at": "2026-10-10T08:30:00Z", "universe": "flavor",
    "application": "Boisson protéinée", "family_requested": "Fruité", "status": "testing",
    "brief": "Shake mangue-passion allégé", "has_compatible_reference": true, "unmet_reason": null,
    "recommendation_confirmed_at": null, "sample_requested_at": "2026-10-12T09:00:00Z",
    "expert_requested": false, "time_to_sample_hours": 48.5, "sample_feedback_decision": "modify",
    "sample_feedback_score": 5, "data_quality_flags": ["legacy_without_events"], "excluded_from_kpi": false
  } ]
}
```

- `live_projects` (première version) reste accepté en **alias** de `projects_fact`. Si les
  deux sont présents, `projects_fact` l'emporte.
- Un `client_id` qui commence déjà par `app-` / `APP-` (casse indifférente) est gardé tel
  quel ; tout autre identifiant est pseudonymisé (`APP-` + SHA-256).
- `source`, `is_synthetic` et `time_to_sample_hours` sont recalculés. Les
  `data_quality_flags` reçus sont conservés et complétés par nos contrôles, et
  `excluded_from_kpi = true` reçu est respecté. Les textes sont nettoyés (`application` en
  minuscules).

```json
// Sortie (les deux routes) — valeurs réelles avec la ligne ci-dessus
{
  "contract_version": "1.0",
  "generated_at": "2026-12-01T10:00:00Z",
  "projects_fact": [ { "project_id": "SYN-001", "...": "100 lignes synthétiques + les lignes de l'application" } ],
  "kpis": {
    "north_star": 0.4523809523809524,
    "proposal_to_sample": 0.8115942028985508,
    "median_time_to_sample_hours": 86.22,
    "no_compatible_reference_rate": 0.17857142857142858,
    "sample_validation_rate": 0.5333333333333333,
    "funnel": [
      { "stage": "initiated", "count": 84 },
      { "stage": "compatible_reference", "count": 69 },
      { "stage": "recommendation_confirmed", "count": 53 },
      { "stage": "sample_requested", "count": 47 },
      { "stage": "sample_validated", "count": 13 }
    ],
    "unmet_heatmap": [ { "universe": "flavor", "application": "shake protéiné", "family_requested": "Gourmand", "count": 2 } ],
    "families_requested": [ { "universe": "flavor", "family_requested": "Fruité", "count": 15 } ]
  },
  "projects": [ "... alias de projects_fact (première version)" ],
  "kpi": { "filters": {}, "global": { "projects": 84, "north_star": 0.4524, "...": "arrondis" },
           "by_universe": { "flavor": { "...": 0 }, "fragrance": { "...": 0 } } },
  "quality": { "rows_total": 101, "rows_excluded_from_kpi": 17, "by_flag": { "...": 0 }, "by_source": { "app": 1, "synthetic": 100 } }
}
```

(Listes `unmet_heatmap` et `families_requested` tronquées.) Dans `kpis`, les taux sont
**exacts** (sans arrondi) et valent `null` quand le dénominateur est nul. Le funnel est
cumulatif : voir le point ouvert dans [`ANALYTICS.md`](ANALYTICS.md). `projects`, `kpi`
et `quality` sont gardés pour les clients de la première version. Un projet invalide n'est
pas rejeté : il est renvoyé avec ses `data_quality_flags` et `excluded_from_kpi = true`.

### Erreurs

| Code | Cas |
|---|---|
| `404` | commande introuvable (`/orders`), ou aucune source trouvée (`/ask`) |
| `422` | requête invalide (question vide, `domain` inconnu, `top_k` hors 1–20) |
| `502` | Ollama injoignable ou en erreur pendant la génération (`/ask`) |
| `503` | base vectorielle vide : lancer `python ingest.py` ; ou rapports absents (`/evaluation`) |

## Identifiants utiles pour une démo

| Type | Exemples |
|---|---|
| Commandes | `ORD-2026-007` (expédiée), `ORD-2026-005` (en production), `ORD-2026-008` (confirmée), `ORD-2026-010` (annulée), `CMD-2026-002` (devis envoyé) |
| Projets | `PJ-003` lessive Lumina Laundry (rectification, V3 en cours), `PJ-001` shake NutriPeak (livré après 3 versions), `PJ-006` boisson Kinetic (échantillon en attente de retour) |
| Produits | `FLV-201` Mangue Passion, `FRG-105` Fraîcheur Linge Pur, `FRG-110` Thé Vert Hypoallergénique |
