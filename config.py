"""Configuration partagée de la plateforme de commande intelligente.

Les paramètres peuvent être surchargés par des variables d'environnement.
Exemple :
    EMBED_MODEL=qwen3-embedding:4b
"""

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent


# -------------------------------------------------------------------
# Ollama
# -------------------------------------------------------------------

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# Modèle qui rédige la réponse RAG.
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:3b")

# Longueur maximale d'une réponse (en tokens) : limite la latence sur CPU.
MAX_ANSWER_TOKENS = int(os.getenv("MAX_ANSWER_TOKENS", "300"))

# Baseline initiale. Plus tard, le benchmark comparera notamment :
# - nomic-embed-text
# - qwen3-embedding:0.6b
# - qwen3-embedding:4b
EMBED_MODEL = os.getenv("EMBED_MODEL", "qwen3-embedding:4b")


# -------------------------------------------------------------------
# ChromaDB
# -------------------------------------------------------------------

CHROMA_DIR = Path(os.getenv("CHROMA_DIR", str(BASE_DIR / "chroma_db")))
COLLECTION_NAME = os.getenv("COLLECTION_NAME", "intelligent_ordering_rag")


# -------------------------------------------------------------------
# Dataset et découpage
# -------------------------------------------------------------------

# Corpus synthétique généré par generate_dataset.py.
DATASET_PATH = Path(
    os.getenv("DATASET_PATH", str(BASE_DIR / "givaudan_data.txt"))
)

# Taille maximale d'un morceau de texte indexé.
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "800"))

# Nombre de paragraphes conservés entre deux morceaux.
CHUNK_OVERLAP_PARAGRAPHS = int(
    os.getenv("CHUNK_OVERLAP_PARAGRAPHS", "1")
)


# -------------------------------------------------------------------
# Recherche
# -------------------------------------------------------------------

TOP_K = int(os.getenv("TOP_K", "4"))

# Reclassement des résultats (rerank.py) : références exactes et type de
# question. RERANK=0 pour le désactiver et comparer.
RERANK = os.getenv("RERANK", "1") != "0"

# Réponses directes depuis les données structurées (direct_answers.py) pour les
# questions citant une référence ; DIRECT_ANSWERS=0 pour tout faire passer par le LLM.
DIRECT_ANSWERS = os.getenv("DIRECT_ANSWERS", "1") != "0"

# Demande de recommandation sans produit fini (« je cherche un arôme frais ») :
# /ask demande d'abord l'application (clarify.py) ; CLARIFY=0 pour le désactiver.
CLARIFY = os.getenv("CLARIFY", "1") != "0"

# Types de documents propres à un client (cloisonnement par client_id, ticket hackathon-app#31) :
# un client ne voit que les siens ; tous les autres types (produits, matières premières, FAQ,
# base de connaissances) sont communs.
CLIENT_DOCUMENT_TYPES = ("client", "project", "sample", "order")

# Mode léger (poste sans GPU ni Ollama, ~180 Mo de mémoire) : recherche TF-IDF + reclassement,
# sans Ollama ni ChromaDB (light_search.py). Mêmes routes, même Swagger. Désactivé par défaut.
LIGHT_MODE = os.getenv("LIGHT_MODE", "0") == "1"

# Sécurité (désactivée si vide ou 0, pour ne rien changer en local) :
# - jeton exigé dans l'en-tête X-Analytics-Token pour POST /analytics/refresh ;
# - nombre maximal de requêtes par minute et par adresse IP ;
# - nombre maximal de projets acceptés par POST /analytics/refresh.
ANALYTICS_TOKEN = os.getenv("ANALYTICS_TOKEN", "")
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "0"))
MAX_REFRESH_PROJECTS = int(os.getenv("MAX_REFRESH_PROJECTS", "5000"))

# Origines web autorisées à appeler l'API (CORS), séparées par des virgules.
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
# -------------------------------------------------------------------
# Fichiers du prototype conversationnel
# -------------------------------------------------------------------

# Base de connaissances RAG : produits, suggestions, personnalisation,
# FAQ et processus de commande.
KNOWLEDGE_BASE_PATH = Path(
    os.getenv(
        "KNOWLEDGE_BASE_PATH",
        str(BASE_DIR / "data" / "rag_knowledge_base_prototype.csv"),
    )
)

# Données fictives de suivi de commandes. Elles ne doivent pas être
# indexées dans ChromaDB : elles sont consultées directement par l'API.
ORDERS_TRACKING_PATH = Path(
    os.getenv(
        "ORDERS_TRACKING_PATH",
        str(BASE_DIR / "data" / "orders_tracking_prototype.csv"),
    )
)

# Commandes du dataset synthétique (ORD-2026-xxx), générées par
# generate_dataset.py au même format que ORDERS_TRACKING_PATH.
# Également consultées par GET /orders/{order_id}.
DATASET_ORDERS_PATH = Path(
    os.getenv(
        "DATASET_ORDERS_PATH",
        str(BASE_DIR / "data" / "orders_tracking_dataset.csv"),
    )
)

