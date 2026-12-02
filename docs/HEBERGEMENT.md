# Hébergement de l'API

Deux versions du même code, avec les mêmes routes et le même Swagger :

| | Version complète | Version légère (`LIGHT_MODE=1`) |
|---|---|---|
| Recherche (`/search`) | embeddings `qwen3-embedding:4b` (ChromaDB) | TF-IDF + reclassement, sans IA |
| Qualité mesurée (30 cas) | bon document 28/28, MRR 0,964 | bon document dans le top 4 : 96,4 %, MRR 0,869 |
| `/ask`, question ouverte | réponse rédigée par `qwen2.5:3b` | liste des documents les plus pertinents, sans texte inventé |
| `/ask`, référence, commande, formule, brief vague | réponse directe depuis les données | identique |
| `/orders`, `/evaluation`, `/analytics/*` | identique | identique |
| Mémoire | ~8 Go | ~180 Mo |
| Où | poste local + ngrok (démo), Modal | Render, offre gratuite |

## Version légère sur Render (gratuit)

`render.yaml` décrit le service. Pour le créer :

1. Créer un compte sur [render.com](https://render.com) avec **GitHub** (« Sign in with GitHub »).
   **Ne jamais saisir de carte bancaire** : si Render en demande une, arrêter et utiliser un autre hébergeur.
2. **New → Blueprint**, choisir le dépôt `equipe10`, branche `main`. Render lit `render.yaml`.
3. **Apply**. La première installation prend quelques minutes.
4. Vérifier `https://<nom-du-service>.onrender.com/health` : `"mode": "light"` et `"indexed_documents": 123`.
5. Donner l'adresse à l'équipe Tech : `DATA_API_URL=https://<nom-du-service>.onrender.com`.

Chaque fusion sur `main` redéploie automatiquement. La CI (`.github/workflows/tests.yml`,
job `mode-leger`) installe exactement `requirements-light.txt` et vérifie que l'API démarre
et répond : une PR qui casserait la version hébergée est signalée avant la fusion.

Limites de l'offre gratuite : le service s'endort après 15 minutes sans requête et met environ
une minute à répondre à la requête suivante ; le résultat de `POST /analytics/refresh` est
gardé en mémoire et disparaît quand le service s'endort (`GET /analytics/snapshot` recalcule
alors les projets synthétiques).

## Sécurité

| Protection | Réglage | Valeur sur Render |
|---|---|---|
| Limite de requêtes par adresse IP (réponse 429 au-delà) | `RATE_LIMIT_PER_MINUTE` | 120 |
| Taille maximale d'un envoi à `POST /analytics/refresh` (réponse 413) | `MAX_REFRESH_PROJECTS` | 5 000 |
| Jeton pour `POST /analytics/refresh` (en-tête `X-Analytics-Token`, réponse 401) | `ANALYTICS_TOKEN` | à définir dans le tableau de bord Render quand l'application envoie l'en-tête |
| Aucun chemin de fichier du serveur dans `/health` | mode léger | automatique |

- Aucun secret n'est écrit dans le dépôt : `ANALYTICS_TOKEN` se définit uniquement dans
  l'onglet **Environment** de Render (et dans le `.env` de l'application Tech).
- Les données servies sont **synthétiques** ; les projets envoyés par l'application sont
  pseudonymisés (`client_id`) avant tout calcul (voir [ANALYTICS.md](ANALYTICS.md)).
- Ces réglages sont désactivés par défaut : en local, rien ne change.

## Version complète

- **Démo** : `uvicorn api:app` sur le poste, puis `ngrok http 8000` (partage de connexion du
  téléphone : le réseau de l'école bloque ngrok).
- **Modal** (`modal_app.py`) : crédits gratuits mensuels ; le service s'arrête quand ils sont
  épuisés, sans jamais rien facturer tant qu'aucune carte n'est enregistrée. L'index est
  reconstruit automatiquement si les données ou le modèle d'embeddings changent.
