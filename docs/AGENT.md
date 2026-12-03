# Agent de qualification du brief

**Ce n'est pas un second chatbot.** C'est la logique de questions et de vérification de
**notre IA** :
- `/ask` l'utilise pour relancer un brief vague ;
- la recherche (`rerank.py`) applique les mêmes règles du catalogue ;
- l'application la reçoit précompilée dans le pack de données
  ([PACK_TECH.md](PACK_TECH.md)), à la place de ses 4 questions génériques.

Réponse au retour de pré-soutenance :

| Retour du jury | Réponse de l'équipe Data |
|---|---|
| « Les questions du chatbot sont très génériques » | Les questions dépendent de l'univers et du produit fini. Chacune vient d'une cause réelle de retouche d'échantillon et affiche son « pourquoi ». |
| « Si ce n'est pas voulu et que vous ne pouvez pas le défendre, ça ne devrait pas être dessus » | Agent déterministe : chaque question, option, recommandation et alerte se justifie par une donnée (fiche produit, historique d'échantillons, réglementation UE). Aucun texte généré qu'on n'aurait pas relu (voir « Limites »). |
| « Risque d'augmenter la commande d'échantillons de façon pas très qualifiée » | L'agent vérifie, avant tout échantillon, les critères qui ont causé les retouches passées. Le résultat dit si le brief est qualifié. Sinon il oriente vers un expert, avec la raison et l'alternative la plus proche. |
| « Appuyez-vous plus sur Givaudan, ses données » | Les questions reposent sur les données métier (stabilité pH et chaleur, marchés autorisés, certifications, dosage, délais) et sur la réglementation réelle : 14 allergènes alimentaires (UE 1169/2011) et 26 allergènes parfumants (CE 1223/2009). |

Code : [`agent.py`](../agent.py). Version précompilée : [`data/agent/agent_precompile.json`](../data/agent/agent_precompile.json),
générée par [`precompile_agent.py`](../precompile_agent.py). Tests : [`tests/test_agent.py`](../tests/test_agent.py).

## Pourquoi ces questions : ce que disent nos échantillons

Sur 17 échantillons envoyés (16 avec un retour), **9 sont revenus « à modifier »**. Chaque fois, une question posée avant l'échantillon aurait permis de couvrir la cause :

| Cause | Retouches | Retours clients | Question de l'agent |
|---|---|---|---|
| Profil | 3 | « Trop boisé, manque de rondeur crémeuse », « note musquée trop dominante », « le yuzu est trop amer » | `profil` |
| Intensité / tenue | 3 | « la mangue manque d'intensité », « presque plus rien sur le linge sec », « parfum trop discret » | `intensite` |
| Sucrosité | 1 | « trop sucré : la note miel écrase le néroli » | `sucrosite` |
| Procédé | 2 | « trop acide en bouche », « l'arôme s'affaiblit après la cuisson à 190 °C » | `procede` |
| Arrière-goût de protéine | 1 | « arrière-goût de protéine encore perceptible » | `masquant` |

Le classement est dans `REWORK_CAUSES` (`agent.py`). Un test vérifie que **chaque** retouche du dataset y figure.

## Déroulé d'une conversation

1. **Univers** : arôme ou fragrance (sauf si le brief le dit déjà).
2. **Produit fini** : les familles de l'application (« Boisson protéinée », « Lessive ou entretien »…), ou « Autre produit » pour les 18 applications du catalogue hors familles (chips, shampooing, parfum fin…).
3. **Trois questions au plus**, choisies parmi :

| Clé | Arômes | Fragrances | Type |
|---|---|---|---|
| `profil` | famille de goût (Fruité, Gourmand…), avec des exemples du catalogue | famille olfactive | préférence |
| `masquant` | boisson protéinée seulement : arrière-goût à masquer ? Si oui, le masquant FLV-214 est ajouté en complément | — | complément |
| `procede` | selon le produit : pasteurisation/UHT, pH acide, édulcorants, cuisson au four ≥ 180 °C | base alcaline (lessive, savon), douce (gel douche, crème), alcool ou cire | contrainte |
| `allergenes` | sans lait, sans fruits à coque, sans gluten | aucun allergène parfumant à déclarer | contrainte |
| `certification` | vegan, halal, casher, bio | vegan, Ecolabel | contrainte |
| `sucrosite` | peu sucré, modérément sucré, sucré (profil sensoriel) | sèche, légèrement douce, douce et sucrée | préférence |
| `intensite` | légère, équilibrée, intense | discrète, équilibrée, longue tenue | préférence |
| `naturalite` | « 100 % naturel », « naturel » | au moins 50 % ou 25 % d'origine naturelle | contrainte |
| `marche` | pays de lancement (marchés autorisés des références) | idem | contrainte |

Règles qui rendent les questions spécifiques plutôt que génériques :

- **Une question n'est posée que si elle change quelque chose.** Une préférence doit départager des références. Une contrainte doit pouvoir en écarter au moins une. Sinon elle est sautée.
- **Les préférences s'arrêtent à 3 références** : au-delà, le client choisit parmi les cartes. Les contraintes sont toujours vérifiées, pour savoir avant l'échantillon si elles sont tenues.
- **Chaque option affiche le nombre de références restantes** (`count`). Une option à 0 (`expert: true`) mène à un expert, pas à un échantillon au hasard.
- **Toujours une porte de sortie** : « peu importe », « je ne sais pas encore » ou « aucune contrainte ».
- **Le brief libre pré-remplit les réponses** (`parse_brief`, règles livrées à l'application dans `brief_cues`). « … avec un masquant pour l'arrière-goût de protéine » répond déjà à la question du masquant. « Arôme vanille pour un yaourt bio sans lactose » donne Produit laitier, profil Gourmand, bio, sans lait : l'agent ne repose pas ces questions.

## Résultats

**Recommandations** (`type: "result"`) : 3 références au plus. Les références commandables passent en premier, puis par délai de fabrication. Chaque référence comporte :

- `explanation` : profil, critères respectés, dosage, délai, quantité minimale et prix (tout vient de la fiche) ;
- `checks` : chaque critère du client, avec la donnée de la fiche qui le prouve ;
- `warnings` : diffusion restreinte, produit en développement, allergènes à déclarer ;
- `orderable` : commandable aujourd'hui ou non.

Le résultat donne aussi :

- `qualification` : le brief couvre-t-il les causes de retouche ? Sinon, la liste des risques restants (`open_risks`) ;
- `sample` : un conseil d'échantillon et la politique de la FAQ (2 kg gratuits par version, V1 à V3 incluses, 350 € à partir de la V4) ;
- `complement` : le masquant de protéine si le client l'a demandé.

**Expert** (`type: "expert"`) : aucune référence ne réunit tous les critères. Le nœud contient :

- `unmet_reason` : même code que les KPI (`allergen`, `certification`, `application`, `status`, `no_match`). Ce besoin non couvert alimente la carte des besoins du tableau de bord ;
- `alternatives` : ce qui conviendrait si l'on renonçait à un critère, par exemple « Sans le critère profil gourmand, Pêche Abricot (FLV-208) conviendrait ».

Exemple : boisson protéinée, profil fruité, masquant, pasteurisation donne Mangue Passion (FLV-201). Les critères sont vérifiés sur la fiche (« stable de pH 3 à 7, résiste à la pasteurisation »), le brief est qualifié, et le masquant FLV-214 est ajouté.

## Version précompilée (pour l'application)

`data/agent/agent_precompile.json` contient **toutes les conversations possibles** : 891 étapes (263 questions, 338 résultats, 290 orientations expert), **en français (`nodes`), anglais et allemand (`translations.en`, `translations.de`)**, avec les mêmes identifiants et les mêmes valeurs dans les trois langues (environ 3,7 Mo). L'application le parcourt sans appel réseau ni modèle d'IA.

```text
{
  "format_version": "1.0",
  "root": "<id>",                         // première question (univers)
  "entries": {                            // pour sauter les étapes déjà connues
    "flavor": {
      "application_question": "<id>",
      "by_application": { "Produit laitier": "<id>", "autre:chips": "<id>", ... }
    },
    "fragrance": { ... }
  },
  "nodes": {
    "<id>": { "type": "question", "key": "procede", "question": "...", "why": "...",
              "options": [ { "value": "chaleur", "label": "...", "count": 2,
                             "expert": false, "next": "<id>" }, ... ] },
    "<id>": { "type": "result", "summary": "...", "recommendations": [...],
              "qualification": {...}, "sample": {...} },
    "<id>": { "type": "expert", "summary": "...", "unmet_reason": "allergen",
              "alternatives": [...] }
  },
  "products": { "PR-001": { "reference": "FLV-201", "name": "...", "pitch": "...", ... } },
  "evidence": { "samples_reworked": 9, "reworks_by_question": {...}, ... }
}
```

Parcours côté application (pseudo-code) :

```js
let node = data.nodes[data.entries[universe].by_application[application]];
while (node.type === "question") {
  const choice = await ask(node.question, node.why, node.options);  // boutons
  node = data.nodes[node.options.find(o => o.value === choice).next];
}
show(node);  // "result" : cartes ; "expert" : orientation + alternatives
```

Le même contenu est servi en direct par l'API :

- `POST /agent/next` : une étape, à partir de `{brief, universe, application, answers}`. Une réponse invalide renvoie une erreur 422 avec la liste des valeurs possibles.
- `GET /agent/precompile` : le fichier entier.

Régénérer après un changement de données : `python precompile_agent.py`. Le test `test_precompile_a_jour` échoue si le fichier versionné n'est plus à jour.

## Réglages (curseurs) : ce qu'on peut défendre

Le jury a demandé : « si j'augmente quelque part, ça réduit ailleurs ? ». Côté données, la réponse est **non**. Chaque réglage correspond à un attribut indépendant, mesuré pour chaque référence, à 3 niveaux. Ce n'est pas un pourcentage de formule : la formule est confidentielle, et l'assistant refuse de la donner. Il n'y a donc pas de total à 100 %.

### Profil sensoriel : les données derrière chaque curseur

Les curseurs et le radar de l'application (`lexicon.ts`) ont 4 axes, sur l'échelle 0 / 50 / 100. Jusqu'ici, l'application **devinait** leurs positions à partir des mots des fiches. Chaque référence a maintenant des valeurs mesurées, dans [`data/raw/sensory_profiles.csv`](../data/raw/sensory_profiles.csv) (table générée par `generate_dataset.py`, avec ses contrôles) :

| Axe de l'application | Donnée | Source |
|---|---|---|
| `warmth` (Frais ↔ Gourmand / Chaud) | `fraicheur_chaleur` : 0 frais (agrumes, menthe, marine), 100 gourmand ou chaud (vanille, boisé) | profil sensoriel |
| `sweetness` (Sucrosité perçue) | `sucrosite` : 0 peu sucré ou sec, 100 sucré ou doux | profil sensoriel |
| `intensity` | intensité de la fiche : faible 0, moyenne 50, forte 100 | fiche produit |
| `naturalness` | « 100 % naturel » 100, « naturel » 50, « nature-identique » 0 ; parfums : part d'origine naturelle | fiche produit |

Pour les arômes, deux axes de plus : `acidite` et `amertume` (causes de retouche « trop acide », « trop amer »).

Règles qui rendent ces données défendables :
- chaque valeur est **justifiée par les mots du profil** de la fiche (colonne `justification`), par exemple PR-024 « néroli, fleur d'oranger, miel » donne une sucrosité de 100 ;
- elles respectent les **positions par famille de l'application** (`FAMILY_POSITIONS` : gourmand = chaud et sucré, agrume = frais et peu sucré…) ; c'est vérifié à chaque génération du dataset ;
- le masquant n'a pas de goût propre : ses valeurs sont vides.

Le pack de données donne ces positions prêtes à l'emploi pour chaque fiche (`catalogue[...].radar`).

## Langues

L'application parle français, anglais et allemand. L'agent aussi :
- **`POST /agent/next`** accepte `lang` (`fr`, `en`, `de`) ;
- **le fichier précompilé** contient les trois langues ;
- **les textes du catalogue** (profils, stabilité, applications, allergènes, pays, statuts, retours clients cités) sont traduits dans [`data/reference/i18n_catalogue.json`](../data/reference/i18n_catalogue.json) ; les noms de produits sont des noms de marque, non traduits ;
- **un brief en anglais ou en allemand est compris** : « A vanilla flavour for an organic yogurt, lactose-free » et « Ein Vanillearoma für einen Bio-Joghurt, laktosefrei » donnent les mêmes réponses pré-remplies que le français (mots composés allemands compris).

Les tests vérifient que chaque étape existe dans les trois langues avec les mêmes valeurs, et qu'aucun texte français ne reste dans les versions anglaise et allemande.

## Limites

- Catalogue synthétique de 30 références : beaucoup de chemins aboutissent à 1 référence ou à un expert. Avec le vrai catalogue Givaudan, les mêmes règles donneront plus de choix.
- Les causes de retouche reposent sur 9 retouches : c'est un signal, pas une statistique. Il faudra les recalculer sur l'historique réel des échantillons.
- **Accroches rédigées par IA testées puis écartées.** Avec `qwen2.5:3b` en local, 22 accroches sur 30 passaient les contrôles automatiques, mais la relecture y trouvait encore des fautes et des inventions (« sublimerait la parfum », « boissons végétaliennes », « notes néroliennes »). Les accroches publiées reprennent donc les fiches. L'option `--llm` reste disponible pour un modèle plus grand.
