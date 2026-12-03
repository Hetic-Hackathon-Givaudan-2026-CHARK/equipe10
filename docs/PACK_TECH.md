# Pack de données pour l'application (`chark_data_pack.json`)

**Fichier :** [`data/export/chark_data_pack.json`](../data/export/chark_data_pack.json), environ 8,7 Mo, généré par
[`export_tech_pack.py`](../export_tech_pack.py) avec la version complète de notre IA.

**But :** l'application garde notre IA même si notre service (ngrok) ne répond pas le jour de
la présentation. Les résultats de notre IA sont **précalculés** et embarqués dans l'application.
Rien ne change quand le service répond : le pack ne sert que de repli, et de source pour les
questions et les contrôles.

## Versions

| Version | Contenu |
|---|---|
| 1.0 | Première livraison : 194 briefs en français, questions, catalogue enrichi, référentiels. |
| **1.1** | Trois langues : `conversation.translations.en` / `.de`, `catalogue[...].translations`, 362 briefs en français, anglais et allemand. Profil sensoriel : `catalogue[...].sensory` et `catalogue[...].radar`. Question de sucrosité. Recherche V2.3. `search_cache` non filtré par client : à passer par `keepForClient`. Texte des sources coupé à 400 caractères. |

| **1.2** | `conversation.brief_cues` : règles qui pré-remplissent les réponses du pack à partir du brief (voir « Pré-remplir les réponses »). Lecture du masquant. |

| **1.3** | Question du masquant avec « Je ne sais pas encore » ; masquant compris sans le mot ; un profil lu dans le brief qui n'existe pas pour le produit fini n'élimine plus tout ; `search_cache` recalculé avec la recherche V2.4 (voir [TESTS_COMPREHENSION.md](TESTS_COMPREHENSION.md)). |

`pack_version` et `changelog` sont dans le fichier. Toute modification du pack change son numéro de version.

## Contenu

| Clé | Contenu | Où s'en servir dans `hackathon-app` |
|---|---|---|
| `search_cache` | 362 briefs en **français, anglais et allemand**, et pour chacun la réponse de notre `POST /search` (embeddings `qwen3-embedding:4b` + reclassement, `top_k` 10), **au format de `/search`** : `document_type`, `text` (coupé à 400 caractères), `metadata.product_id`, `metadata.client_id`… | `api/src/data.ts`, `searchData` : dans le `catch`, au lieu de `return []` |
| `keyword_rule` | la règle de rapprochement d'un brief avec le cache (mots, mots vides, seuil) | idem |
| `conversation` | les questions précises (par univers et produit fini), leur « pourquoi », le nombre de références par réponse, puis les recommandations vérifiées ou l'orientation expert, **en français (`nodes`), anglais et allemand (`translations`)** | le chat de l'étape « Votre idée » (`web/src/main.ts`), à la place des 4 questions génériques |
| `catalogue` | les 30 fiches enrichies : familles de l'app, codes d'allergènes UE, plage de pH, tenue à la chaleur et à la cuisson, compatibilité édulcorants, certifications, part naturelle, statut, **profil sensoriel et positions du radar** (`radar` : `warmth`, `sweetness`, `intensity`, `naturalness`, échelle 0 / 50 / 100 de `lexicon.ts`), **textes traduits** (`translations.en`, `translations.de`) | `api/src/compatibility.ts` (contrôles), `sensory.ts` (radar et curseurs, au lieu de deviner les positions à partir des mots), cartes de propositions |
| `references` | familles de produit fini de l'app ↔ applications du catalogue ; allergènes réglementaires UE (14 alimentaires, 26 parfumants) | contrôles et libellés |

Mêmes identifiants que le seed (`PR-…`, `CL-…`) : aucune correspondance à faire.

## Briefs précalculés

- les **scénarios de démo** de l'application : parcours 1 (Léa) « Un arôme vanille-caramel sans sucre ajouté pour ma boisson protéinée, vendue en France », parcours 2 (Marc) « Un parfum d'ambiance pour nos bougies, sans allergène à déclarer », et les 6 briefs des projets de démo ;
- nos **10 questions de recommandation** de test (30 cas de référence et 10 inédits) ;
- **chaque produit pour chacune de ses applications** (« Un arôme fraise des bois pour yaourt ») ;
- **chaque profil pour chaque application** (« Un arôme fruité pour yaourt ») et pour chaque famille de l'app (« Un parfum solaire pour savon ou gel douche ») ;
- **en anglais et en allemand** : les deux parcours de démo, et chaque produit pour chacune de ses applications (« A ripe strawberry flavour for yogurt », « Ein Aroma mit reife Erdbeere für Joghurt »).

## Repli de la recherche (`data.ts`)

1. Mots-clés du brief, selon `keyword_rule` : minuscules sans accents, mots entiers de 4 lettres ou plus, sans le « s » ou « x » final, sans les mots vides de la liste.
2. Parmi les entrées du **même `domain`** (`dairy_aroma` ou `fragrance`), garder celle dont les `keywords` recouvrent le mieux ceux du brief : indice de Jaccard = mots communs / mots réunis.
3. Si l'indice vaut au moins `min_jaccard` (0,3), traiter ses `sources` **exactement comme la réponse de `/search`** : `keepForClient` puis le classement. Sinon, garder le comportement actuel (`[]`, classement par les mots du brief).

```ts
// À appeler dans le catch de searchData (pack chargé une fois au démarrage)
const plain = (t: string) => t.toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '');
function keywords(text: string): Set<string> {
  const stop = new Set(pack.keyword_rule.stopwords);
  return new Set((plain(text).match(/[a-z]{4,}/g) ?? [])
    .filter((w) => !stop.has(w))
    .map((w) => w.replace(/(?<=[a-z]{3})[sx]$/, '')));
}
function cachedSearch(brief: string, domain: string): unknown[] {
  const wanted = keywords(brief);
  let best: { sources: unknown[] } | undefined, bestScore = 0;
  for (const entry of pack.search_cache) {
    if (entry.domain !== domain) continue;
    const cached = new Set<string>(entry.keywords);
    const common = [...wanted].filter((w) => cached.has(w)).length;
    const score = common / new Set([...wanted, ...cached]).size;
    if (score > bestScore) { best = entry; bestScore = score; }
  }
  return best && bestScore >= pack.keyword_rule.min_jaccard ? best.sources : [];
}
```

L'implémentation de référence est `lookup()` dans `export_tech_pack.py`. Elle est testée sur 15 briefs **écrits autrement** que ceux du cache, en français, anglais et allemand : chaque fois, la bonne fiche arrive en tête. Exemples : « arôme fraise pour yaourt » donne Fraise des Bois, « parfum coco pour crème solaire » donne Coco Monoï, « un arôme pour des chips au barbecue » donne Fumé Barbecue. Un brief sans rapport ne déclenche pas de repli.

## Questions (`conversation`)

Format et parcours : voir [AGENT.md](AGENT.md), section « Version précompilée ». En bref, on part de
`conversation.entries[univers].by_application[produit fini]` et on suit `option.next` jusqu'à un
nœud `result` ou `expert`. Les textes sont rédigés et en français, il n'y a rien à inventer.

## Pré-remplir les réponses à partir du brief (`conversation.brief_cues`, 1.2)

Sans cette étape, le chat repose des questions auxquelles le brief répond déjà. Exemple : « Je cherche un arôme fruité pour une boisson protéinée pasteurisée, avec un masquant pour l'arrière-goût de protéine » fait reposer la question du masquant.

Avant de rejouer la conversation (`replay`), il faut calculer les réponses que le brief donne déjà.

1. Mettre le texte en minuscules et sans accents.
2. Parcourir `brief_cues.rules` dans l'ordre. Pour chaque `key`, la **première** règle qui s'applique donne la réponse :
   - son `universes` doit contenir l'univers du projet (`unknown` sert quand l'univers n'est pas encore connu) ;
   - son `pattern` (expression régulière compatible JavaScript) doit trouver une correspondance.
3. Si aucune règle n'a donné `profil`, utiliser `brief_cues.ingredients[univers]` :
   - chaque mot du brief de 5 lettres ou plus désigne les familles d'un ingrédient s'il lui est égal, ou s'il commence par cet ingrédient suivi de 4 lettres au moins (mots composés allemands : « Erdbeeraroma ») ;
   - le profil n'est retenu que si une seule famille est désignée.
4. Ajouter ces réponses à `packAnswers` **sans écraser** celles que le client a données dans le chat.
5. Pendant le `replay`, ignorer une réponse pré-remplie qui n'est pas une option de la question (par exemple `edulcorants` pour une boisson protéinée) : poser alors la question normalement.

Résultat sur l'exemple : `{"masquant": "oui", "procede": "chaleur", "profil": "Fruité"}`. Le chat passe directement aux questions restantes.

L'implémentation de référence est `apply_brief_cues()` dans `agent.py`. Notre propre lecture du brief (`parse_brief`) l'utilise : les deux donnent toujours le même résultat.

## Mise à jour

Côté Data, après un changement de données :

```bash
python precompile_agent.py && python export_tech_pack.py   # version complète : Ollama + index
```

Les tests `tests/test_tech_pack.py` vérifient que le pack est cohérent avec le code : briefs,
conversation, catalogue, format `/search`, repli.

## Qualité de la recherche embarquée

Le pack est calculé avec le reclassement **V2.3**. Il ajoute une règle : une fiche prévue pour
le produit fini cité passe devant, ainsi que celles du profil cité et celles dont le profil contient
l'ingrédient cité, en français, anglais ou allemand. Recherche seule :

| Jeu | Avant (V2.2) | Après (V2.3) |
|---|---|---|
| 30 cas de référence : MRR | 0,964 | **1,000** |
| 10 cas inédits : MRR | 0,944 | **1,000** |
| Version légère sans IA : MRR | 0,869 | **0,917** |
