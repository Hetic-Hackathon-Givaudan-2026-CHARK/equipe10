"""Recherche sans IA pour le mode léger (LIGHT_MODE=1).

Même index que ingest.py (dataset synthétique + base de connaissances), mais en
TF-IDF (scikit-learn) au lieu des embeddings Ollama : quelques Mo de mémoire au
lieu de ~8 Go, ce qui tient sur un hébergement gratuit. Mesuré sur les 30 cas de
référence avec le reclassement (baseline_tfidf.py --rerank) : bon document dans
le top 4 pour 96,4 % des questions, MRR 0,869 (0,964 avec qwen3-embedding:4b).

Le reclassement (rerank.py) et le filtre de domaine restent ceux de api.retrieve.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

import config
import ingest

ENGINE = "TF-IDF lexical (sans IA, scikit-learn)"


def strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


@lru_cache(maxsize=1)
def _index():
    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict] = []
    ingest.add_existing_dataset(config.DATASET_PATH, ids, documents, metadatas)
    ingest.add_knowledge_base(config.KNOWLEDGE_BASE_PATH, ids, documents, metadatas)
    # Même texte que celui envoyé au modèle d'embeddings dans ingest.py.
    texts = [f"{m['title']}\n{d}" for d, m in zip(documents, metadatas)]
    vectorizer = TfidfVectorizer(preprocessor=strip_accents, ngram_range=(1, 2), sublinear_tf=True, min_df=1)
    matrix = vectorizer.fit_transform(texts)
    return vectorizer, matrix, documents, metadatas


def count() -> int:
    return len(_index()[2])


def query(question: str, n_results: int, domain: str = "all") -> list[tuple[str, dict, float]]:
    """(texte, métadonnées, score) des n meilleurs documents, filtre de domaine compris."""
    vectorizer, matrix, documents, metadatas = _index()
    scores = linear_kernel(vectorizer.transform([question]), matrix)[0]
    allowed = None if domain == "all" else {domain, "shared"}
    results = []
    for i in scores.argsort()[::-1]:
        if allowed is not None and metadatas[i].get("domain") not in allowed:
            continue
        results.append((documents[i], metadatas[i], float(scores[i])))
        if len(results) == n_results:
            break
    return results
