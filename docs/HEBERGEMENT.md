# Faire tourner l'API

Décision de l'équipe : **tout tourne en local**, sur le poste de l'équipe Data, avec ngrok
pour la démo. L'application Tech reçoit en plus l'agent **précompilé**
(`data/agent/agent_precompile.json`, voir [AGENT.md](AGENT.md)) : elle peut le parcourir
sans jamais appeler notre serveur.

| | Version complète (par défaut) | Version légère (`LIGHT_MODE=1`) |
|---|---|---|
| Recherche (`/search`) | embeddings `qwen3-embedding:4b` (ChromaDB) | TF-IDF + reclassement, sans IA |
| Qualité mesurée (30 cas) | bon document 28/28, MRR 0,964 | bon document dans le top 4 : 96,4 %, MRR 0,869 |
| `/ask`, question ouverte | réponse rédigée par `qwen2.5:3b` | liste des documents les plus pertinents |
| `/agent/*`, `/orders`, `/evaluation`, `/analytics/*` | identique | identique |
| Mémoire | ~8 Go | ~180 Mo |
| Usage | démo devant le jury | poste sans GPU ni Ollama (par exemple chez l'équipe Tech) |

## Version complète en local + ngrok (démo)

La veille :

```powershell
cd C:\Users\Nadine\Documents\equipe10
git checkout main ; git pull
ollama list                                   # qwen3-embedding:4b et qwen2.5:3b présents
.venv313\Scripts\python.exe ingest.py         # si les données ont changé : 123 documents
```

Le jour J, **sur le partage de connexion du téléphone** (le réseau de l'école bloque ngrok) :

```powershell
# Terminal 1 : l'API
.venv313\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000

# Terminal 2 : le lien public
& "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Ngrok.Ngrok_Microsoft.Winget.Source_8wekyb3d8bbwe\ngrok.exe" http 8000 --url=https://overture-eccentric-finicky.ngrok-free.dev
```

Vérifier `https://overture-eccentric-finicky.ngrok-free.dev/docs`, puis poser une première
question à `/ask` pour charger le modèle (30 s la première fois, ~20 s ensuite). Poste branché,
mise en veille désactivée, deux terminaux ouverts.

Côté application Tech : `DATA_API_URL=https://overture-eccentric-finicky.ngrok-free.dev` et
l'en-tête `ngrok-skip-browser-warning: true` sur chaque appel.

## Version légère (secours)

Sans Ollama, par exemple si les modèles ne démarrent pas le jour de la démo : la recherche
continue de fonctionner (TF-IDF + reclassement), avec les mêmes routes et le même Swagger.
Mêmes dépendances que la version complète (`requirements.txt`).

```powershell
$env:LIGHT_MODE = "1"
.venv313\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
```

Le mode léger est couvert par les tests (`tests/test_light_mode.py`).

## Sécurité (si l'API est exposée)

| Protection | Réglage | Par défaut |
|---|---|---|
| Limite de requêtes par adresse IP (réponse 429 au-delà) | `RATE_LIMIT_PER_MINUTE` | 0 (désactivée) |
| Taille maximale d'un envoi à `POST /analytics/refresh` (réponse 413) | `MAX_REFRESH_PROJECTS` | 5 000 |
| Jeton pour `POST /analytics/refresh` (en-tête `X-Analytics-Token`, réponse 401) | `ANALYTICS_TOKEN` | vide (désactivé) |
| Aucun chemin de fichier du serveur dans `/health` | mode léger | automatique |

Aucun secret n'est écrit dans le dépôt : `ANALYTICS_TOKEN` se définit dans l'environnement
(`$env:ANALYTICS_TOKEN = "..."` avant de lancer l'API) et dans le `.env` de l'application Tech.
Les données servies sont synthétiques ; les projets envoyés par l'application sont
pseudonymisés avant tout calcul ([ANALYTICS.md](ANALYTICS.md)).

## Modal (abandonné)

Le service a d'abord été hébergé sur Modal. Le crédit gratuit mensuel s'est épuisé et le service
s'est arrêté, sans aucune facturation puisqu'aucune carte n'était enregistrée. Le fichier de
déploiement (`modal_app.py`) a été retiré du dépôt le 2 décembre ; il reste dans l'historique Git.
