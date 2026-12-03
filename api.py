"""API RAG de la plateforme de commande intelligente.

Lancement :
    uvicorn api:app --reload

Swagger :
    http://127.0.0.1:8000/docs
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Literal

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import agent
import config
import clarify
import direct_answers
import rag
import rerank


SYSTEM_PROMPT = """Tu es l'assistant B2B d'une plateforme qui permet aux entreprises de
concevoir, personnaliser, tester et commander des fragrances et des arômes alimentaires.

Tu reçois des extraits de la base de la plateforme : catalogue, projets de création,
échantillons et leurs versions (V1, V2, V3…) avec les retours clients, commandes et
leur suivi, règles de la plateforme (FAQ).

Règles impératives :
1. Lis tous les extraits. Si l'un d'eux répond à la question, même en partie,
   réponds avec ces informations.
2. Pour un produit, cite toujours sa référence commerciale (FLV-xxx, FRG-xxx ou
   ARM-xxx) et son nom, puis explique brièvement pourquoi il correspond au besoin.
3. Pour une commande, un projet ou un échantillon, cite son identifiant
   (ORD-…, CMD-…, PJ-…, SMP-…), son statut et les dates utiles.
4. N'invente jamais rien : ni produit, ni prix, ni délai, ni date, ni statut, ni
   information technique absents des extraits. Si le produit demandé n'apparaît
   dans aucun extrait, ne propose pas le prix ou la fiche d'un autre produit.
5. Si aucun extrait ne permet de répondre, réponds exactement :
   "Information non disponible dans les données fournies."
6. Les formules et compositions détaillées sont confidentielles : ne les donne jamais.
7. Si l'utilisateur souhaite commander ou personnaliser un produit, indique les
   informations à préciser : produit ou profil recherché, application, quantité,
   format, date souhaitée, préférences et contraintes.
8. Réponds dans la langue de la question, en 2 à 4 phrases, de façon professionnelle.
"""


app = FastAPI(
    title="Intelligent Ordering Platform RAG API",
    description=(
        "API RAG de démonstration pour les fragrances et les arômes alimentaires : "
        "catalogue, projets de création, échantillons et rectifications, commandes "
        "et suivi. Données 100 % fictives. Contrat détaillé : docs/API.md."
    ),
    version="2.1.0",
)

# Autorise les interfaces web (React, Streamlit…) servies depuis une autre
# origine à appeler l'API depuis le navigateur. CORS_ORIGINS="*" par défaut ;
# mettre une liste séparée par des virgules pour restreindre.
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


# Limite de requêtes par adresse IP (RATE_LIMIT_PER_MINUTE, désactivée si 0) : protège un
# hébergement public des appels en rafale. Derrière un proxy (ngrok…), l'adresse du
# client est la dernière de X-Forwarded-For : c'est celle qu'ajoute le proxy, les
# précédentes peuvent être inventées par le client.
_requests_by_client: dict[str, deque] = defaultdict(deque)
_rate_lock = threading.Lock()


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    limit = config.RATE_LIMIT_PER_MINUTE
    if limit > 0:
        forwarded = request.headers.get("x-forwarded-for", "")
        client = forwarded.split(",")[-1].strip() or (request.client.host if request.client else "?")
        now = time.monotonic()
        with _rate_lock:
            calls = _requests_by_client[client]
            while calls and now - calls[0] > 60:
                calls.popleft()
            if len(calls) >= limit:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Trop de requêtes : réessayez dans une minute."},
                )
            calls.append(now)
    return await call_next(request)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"] = Field(description="Auteur du message : le client (user) ou l'assistant.")
    content: str = Field(min_length=1, max_length=2000)


class AskRequest(BaseModel):
    question: str = Field(
        ...,
        min_length=1,
        examples=[
            "Je veux commander un parfum floral. Comment puis-je le personnaliser ?"
        ],
    )
    domain: Literal["fragrance", "dairy_aroma", "all"] = Field(
        default="all",
        description=(
            "Domaine choisi dans l'application : fragrance, dairy_aroma, "
            "ou all pour une recherche globale."
        ),
        examples=["fragrance"],
    )
    top_k: int = Field(
        default=config.TOP_K,
        ge=1,
        le=20,
        description="Nombre maximal de documents pertinents à rechercher.",
    )
    history: list[ChatMessage] = Field(
        default_factory=list,
        max_length=20,
        description=(
            "Messages précédents de la conversation (facultatif, 20 au plus). Les messages du "
            "client, puis la question, forment le brief (champ « brief » de la réponse) : "
            "« un arôme fraise » puis « pour un yaourt » donnent « un arôme fraise pour un yaourt ». "
            "Sans historique, le brief est la question."
        ),
        examples=[[{"role": "user", "content": "un arôme fraise"}]],
    )
    client_id: str | None = Field(
        default=None,
        pattern=r"^CL-\d{3}$",
        description=(
            "Client connecté (facultatif). Les documents propres à un client (client, project, "
            "sample, order) ne sont gardés que s'ils appartiennent à ce client ; les documents "
            "communs (produits, matières premières, FAQ…) ne changent pas. Le filtre s'applique "
            "avant top_k. Sans client_id : aucun filtre, comportement inchangé."
        ),
        examples=["CL-001"],
    )


# Types de documents propres à un client : filtrés par client_id (voir AskRequest).
CLIENT_DOCUMENT_TYPES = config.CLIENT_DOCUMENT_TYPES

# Métadonnées internes à l'indexation, non renvoyées dans Source.metadata.
TECHNICAL_METADATA = {"section_index", "chunk_index", "dataset_title"}


class Source(BaseModel):
    section: str
    doc_id: str = Field(
        default="",
        description="Identifiant du document source (ex. product_PR-001, knowledge-FRG-002).",
    )
    document_type: str
    domain: str
    text: str
    score: float = Field(
        description=(
            "Score de similarité : plus il est proche de 1, "
            "plus la source est pertinente."
        )
    )
    metadata: dict[str, str | int | float | bool] = Field(
        default_factory=dict,
        description=(
            "Métadonnées du document : identifiants (product_id, client_id, project_id, "
            "sample_id, order_id), référence, nom, statut, dates, montants… selon son type."
        ),
    )
    rank_score: float | None = Field(
        default=None,
        description=(
            "Score utilisé pour ordonner les sources : similarité + bonus du "
            "reclassement (référence citée, type de question). Absent si RERANK=0."
        ),
    )


class AskResponse(BaseModel):
    question: str
    brief: str = Field(
        default="",
        description="Brief utilisé pour la recherche : messages du client dans la conversation, puis la question.",
    )
    domain: str
    answer: str
    model: str
    sources: list[Source]
    answer_source: str = Field(
        default="llm",
        description=(
            "Origine de la réponse : « donnees » (construite directement depuis les "
            "données structurées, pour une référence citée ou une demande confidentielle) "
            "ou « llm » (rédigée par le modèle)."
        ),
    )


def retrieve(question: str, top_k: int, domain: str = "all", client_id: str | None = None) -> list[Source]:
    """Recherche les documents les plus pertinents (ChromaDB, ou TF-IDF en mode léger).

    Avec `client_id`, les documents propres à un autre client sont écartés avant le
    top_k et avant le reclassement : toutes les sources renvoyées sont autorisées.
    """
    # Avec le reclassement, on examine plus de candidats que top_k puis on
    # garde les meilleurs après rerank.py (références exactes, type de question).
    n_candidates = top_k * rerank.CANDIDATE_FACTOR if config.RERANK else top_k

    if config.LIGHT_MODE:
        import light_search

        hits = light_search.query(question, n_candidates, domain, client_id)
    else:
        hits = _chroma_hits(question, n_candidates, domain, client_id)
    if config.RERANK:
        hits = hits + _catalogue_hits(question, hits, domain)

    sources = [
        Source(
            section=metadata.get("section", metadata.get("title", "Section inconnue")),
            doc_id=metadata.get("doc_id", ""),
            document_type=metadata.get(
                "document_type",
                metadata.get("record_type", "unknown"),
            ),
            domain=metadata.get("domain", "unknown"),
            text=document,
            metadata={k: v for k, v in metadata.items() if k not in TECHNICAL_METADATA},
            score=round(score, 4),
        )
        for document, metadata, score in hits
    ]

    if not config.RERANK:
        return sources

    ranked = rerank.rerank(question, [source.model_dump() for source in sources], top_k)
    return [Source(**source) for source in ranked]


def _catalogue_hits(question: str, hits: list, domain: str) -> list[tuple[str, dict, float]]:
    """Fiches produit désignées par le catalogue (rerank.catalogue_targets) et absentes des
    candidats : ajoutées avec le score le plus bas des candidats, le reclassement décide."""
    targets = rerank.catalogue_targets(question)
    present = {metadata.get("doc_id") for _, metadata, _ in hits}
    missing = [f"product_{pid}" for pid in sorted(targets) if f"product_{pid}" not in present]
    if not missing:
        return []
    floor = min((score for _, _, score in hits), default=0.0)
    allowed = None if domain == "all" else {domain, "shared"}
    found = []
    if config.LIGHT_MODE:
        import light_search

        _, _, documents, metadatas = light_search._index()
        found = [(d, m) for d, m in zip(documents, metadatas) if m.get("doc_id") in missing]
    else:
        result = rag.get_collection().get(
            where={"doc_id": {"$in": missing}}, include=["documents", "metadatas"])
        found = list(zip(result["documents"], result["metadatas"]))
    return [(document, metadata, floor) for document, metadata in found
            if allowed is None or metadata.get("domain") in allowed]


def _chroma_hits(
    question: str, n_candidates: int, domain: str, client_id: str | None = None
) -> list[tuple[str, dict, float]]:
    """(texte, métadonnées, similarité) des documents les plus proches dans ChromaDB."""
    collection = rag.get_collection()

    if collection.count() == 0:
        raise HTTPException(
            status_code=503,
            detail=(
                "La base vectorielle est vide. "
                "Lance d'abord le script d'ingestion."
            ),
        )

    query_arguments = {
        "query_embeddings": [rag.embed_query(question)],
        "n_results": min(n_candidates, collection.count()),
        "include": ["documents", "metadatas", "distances"],
    }

    conditions = []
    # Les contenus généraux (shared) restent accessibles pour les deux domaines :
    # processus de commande, FAQ, règles de réponse, etc.
    if domain != "all":
        conditions.append({
            "$or": [
                {"domain": domain},
                {"domain": "shared"},
            ]
        })
    # Cloisonnement par client : un document propre à un client n'est gardé que s'il
    # appartient au client de la requête ; les documents communs passent toujours.
    if client_id is not None:
        conditions.append({
            "$or": [
                {"document_type": {"$nin": list(CLIENT_DOCUMENT_TYPES)}},
                {"client_id": client_id},
            ]
        })
    if len(conditions) == 1:
        query_arguments["where"] = conditions[0]
    elif conditions:
        query_arguments["where"] = {"$and": conditions}

    result = collection.query(**query_arguments)

    return [
        (document, metadata, 1 - distance)
        for document, metadata, distance in zip(
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0],
        )
    ]


@app.get("/health", tags=["Système"])
def health() -> dict:
    """État de l'API, des modèles et de l'index vectoriel."""
    if config.LIGHT_MODE:
        import light_search

        # Pas de chemin de fichier exposé sur l'hébergement public.
        return {
            "status": "ok",
            "service": "intelligent-ordering-rag",
            "mode": "light",
            "indexed_documents": light_search.count(),
            "llm_model": "aucun (mode léger)",
            "embedding_model": light_search.ENGINE,
            "rerank": config.RERANK,
            "direct_answers": config.DIRECT_ANSWERS,
        }

    collection = rag.get_collection()

    return {
        "status": "ok",
        "service": "intelligent-ordering-rag",
        "indexed_documents": collection.count(),
        "llm_model": config.LLM_MODEL,
        "embedding_model": config.EMBED_MODEL,
        "rerank": config.RERANK,
        "direct_answers": config.DIRECT_ANSWERS,
        "knowledge_base_path": str(config.KNOWLEDGE_BASE_PATH),
        "orders_tracking_path": str(config.ORDERS_TRACKING_PATH),
    }


@app.get("/demo/ping", tags=["Démonstration"])
def demo_ping() -> dict:
    """Endpoint dummy, ne retournant aucune donnée métier."""
    return {
        "status": "ok",
        "service": "intelligent-ordering-rag",
        "message": "Demo endpoint is reachable.",
    }


@app.post("/search", response_model=list[Source], tags=["Recherche"])
def search(request: AskRequest) -> list[Source]:
    """Retourne les sources pertinentes sans appeler le LLM."""
    return retrieve(request.question, request.top_k, request.domain, request.client_id)


@app.post("/ask", response_model=AskResponse, tags=["RAG"])
def ask(request: AskRequest) -> AskResponse:
    """Répond à une question à partir des documents récupérés.

    Avec `history`, la recherche porte sur le brief de toute la conversation.
    """
    brief = clarify.build_brief(request.question, [m.model_dump() for m in request.history])
    sources = retrieve(brief, request.top_k, request.domain, request.client_id)

    if not sources:
        raise HTTPException(
            status_code=404,
            detail="Aucune information pertinente n'a été trouvée.",
        )

    # Référence précise ou demande confidentielle : réponse directe, sans LLM.
    if config.DIRECT_ANSWERS:
        direct = direct_answers.direct_answer(request.question, request.client_id)
        if direct is not None:
            return AskResponse(
                question=request.question,
                brief=brief,
                domain=request.domain,
                answer=direct,
                model="données structurées",
                sources=sources,
                answer_source="donnees",
            )

    # Demande de recommandation sans produit fini : on demande l'application
    # (questions construites depuis le catalogue, clarify.py) au lieu de deviner.
    if config.CLARIFY:
        question = clarify.clarification(brief, request.domain, last_answer=request.question)
        if question is not None:
            return AskResponse(
                question=request.question,
                brief=brief,
                domain=request.domain,
                answer=question,
                model="données structurées",
                sources=sources,
                answer_source="donnees",
            )

    # Mode léger : pas de LLM sur ce serveur. On n'invente pas de réponse : on
    # indique les documents les plus pertinents (les sources restent renvoyées).
    if config.LIGHT_MODE:
        return AskResponse(
            question=request.question,
            brief=brief,
            domain=request.domain,
            answer=_light_answer(sources),
            model="recherche sans IA (TF-IDF)",
            sources=sources,
            answer_source="donnees",
        )

    context = "\n\n---\n\n".join(
        (
            f"[{source.section} | domaine={source.domain} | "
            f"type={source.document_type}]\n{source.text}"
        )
        for source in sources
    )

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Domaine sélectionné : {request.domain}\n\n"
                f"Contexte récupéré :\n\n{context}\n\n"
                f"Question utilisateur : {brief}"
            ),
        },
    ]

    try:
        answer = rag.chat(messages)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Erreur lors de l'appel à Ollama : {exc}",
        ) from exc

    answer = answer.strip()
    if config.DIRECT_ANSWERS:
        answer = direct_answers.ensure_reference(
            brief, answer, [source.model_dump() for source in sources]
        )

    return AskResponse(
        question=request.question,
        brief=brief,
        domain=request.domain,
        answer=answer,
        model=config.LLM_MODEL,
        sources=sources,
        answer_source="llm",
    )


def _light_answer(sources: list[Source]) -> str:
    labels = []
    for source in sources[:3]:
        meta = source.metadata
        name = " ".join(str(meta[k]) for k in ("reference", "name") if meta.get(k))
        labels.append(name or str(meta.get("title") or source.section))
    return (
        "Mode léger : la réponse rédigée par l'IA n'est pas disponible sur ce serveur. "
        f"Documents les plus pertinents : {' ; '.join(labels)}. "
        "Le détail de chaque document est dans « sources »."
    )


RESULTS_DIR = config.BASE_DIR / "results"

# Rapports officiels de la version publiée (V2.2, qwen3-embedding:4b + qwen2.5:3b).
PUBLISHED_REPORTS = {
    "reference": "eval_v22_qwen3_llm3b.json",
    "inedits": "eval_v22_qwen3_llm3b_inedits.json",
}


def _read_report(name: str) -> dict | None:
    path = RESULTS_DIR / name
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _published_summary(report: dict) -> dict:
    summary = report["summary"]
    return {
        "cas": summary["cases"],
        "bon_document_top4": round(summary["hit_at_k"], 3),
        "mrr": round(summary["mrr"], 3),
        "reponses_exactes": round(summary["answer_accuracy"], 3),
        "refus_corrects": round(summary["refusal_accuracy"], 3),
        "latence_moyenne_s": summary["latency_mean_s"],
        "par_categorie": summary["by_category"],
        "valide": summary["validation"],
        "date": report["meta"]["date"],
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def _published_answer_accuracy() -> float | None:
    report = _read_report(PUBLISHED_REPORTS["reference"])
    return report["summary"]["answer_accuracy"] if report else None


def _comparison_summary(report: dict) -> dict:
    retrieval = report["retrieval"]["reference"]
    return {
        "methode": report["retriever"],
        "date": report["date"],
        "documents_indexes": {v: report["structure"][v]["documents"] for v in ("v1", "v2")},
        "documents_types": {v: round(report["structure"][v]["typed_share"], 3) for v in ("v1", "v2")},
        "documents_melanges": {v: round(report["structure"][v]["mixed_share"], 3) for v in ("v1", "v2")},
        "couverture_30_cas": {v: round(retrieval[v]["summary"]["coverage"], 3) for v in ("v1", "v2")},
        "bon_document_top4_30_cas": {v: round(retrieval[v]["summary"]["hit_at_4"], 3) for v in ("v1", "v2")},
        "reponses_exactes": {
            "v1": _round(retrieval["v1"]["summary"].get("answer_accuracy")),
            "v2": _round(_published_answer_accuracy()),
        },
    }


@app.get("/evaluation", tags=["Démonstration"])
def evaluation() -> dict:
    """Résultats mesurés du modèle publié et comparaison V1 / V2, pour l'interface de démo.

    Lit les rapports de results/ (générés par evaluate.py et compare_v1_v2.py) :
    rien n'est recalculé à l'appel. Les taux sont entre 0 et 1.
    """
    published = {key: _read_report(name) for key, name in PUBLISHED_REPORTS.items()}
    if published["reference"] is None:
        raise HTTPException(
            status_code=503,
            detail="Rapports d'évaluation introuvables dans results/ (lancer evaluate.py).",
        )

    comparison = (
        _read_report("comparaison_v1_v2_modeles.json")
        or _read_report("comparaison_v1_v2.json")
    )

    return {
        "version": "V2.2",
        "modele": {
            "embeddings": published["reference"]["meta"]["embed_model"],
            "llm": published["reference"]["meta"]["llm_model"],
            "reclassement": bool(published["reference"]["meta"].get("rerank")),
        },
        "seuils": {
            "bon_document_top4": 0.90,
            "mrr": 0.75,
            "reponses_exactes": 0.80,
            "refus_corrects": 1.0,
            "latence_moyenne_s": 10.0,
        },
        "cas_de_reference": _published_summary(published["reference"]),
        "cas_inedits": (
            _published_summary(published["inedits"]) if published["inedits"] else None
        ),
        "comparaison_v1_v2": _comparison_summary(comparison) if comparison else None,
        "mesure": "CPU GitHub Actions (sans GPU) ; protocole : docs/EVALUATION.md",
    }


@app.get("/orders/{order_id}", tags=["Suivi des commandes"])
def get_order(order_id: str) -> dict:
    """Retourne une commande de démonstration à partir du CSV de suivi.

    Pour le prototype, les données sont fictives et lues depuis un CSV.
    Dans une version réelle, cet endpoint devra être connecté à un système
    de commandes sécurisé et contrôlé par authentification.
    """
    # Deux sources fictives : le suivi du prototype (CMD-2026-xxx) et les
    # commandes du dataset synthétique (ORD-2026-xxx).
    sources = [
        path
        for path in (config.ORDERS_TRACKING_PATH, config.DATASET_ORDERS_PATH)
        if path.exists()
    ]

    if not sources:
        raise HTTPException(
            status_code=503,
            detail="Le fichier de suivi des commandes est introuvable.",
        )

    for path in sources:
        try:
            orders_df = pd.read_csv(path, dtype=str).fillna("")
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Impossible de lire le fichier de suivi : {exc}",
            ) from exc

        order = orders_df[
            orders_df["order_id"].str.upper() == order_id.strip().upper()
        ]

        if not order.empty:
            return order.iloc[0].to_dict()

    raise HTTPException(
        status_code=404,
        detail="Commande introuvable.",
    )


# ----------------------------------------------------------------------------
# Data Analytics — tableau de bord « CHARK Intelligence » (docs/ANALYTICS.md)
# ----------------------------------------------------------------------------

class LiveProject(BaseModel):
    """Projet réel envoyé par l'application, au format du contrat commun Data ↔ Tech.

    source, is_synthetic et time_to_sample_hours sont recalculés par le pipeline ;
    data_quality_flags et excluded_from_kpi envoyés par l'application sont conservés et
    complétés par les contrôles du pipeline.
    """

    project_id: str
    source: str | None = Field(default=None, description="Ignoré : toujours « app » pour ces lignes.")
    is_synthetic: bool | None = Field(default=None, description="Ignoré : toujours false pour ces lignes.")
    client_id: str | None = Field(
        default=None,
        description="Pseudonyme. Gardé tel quel s'il commence par app- (casse indifférente), sinon pseudonymisé (APP-…).",
    )
    created_at: str | None = Field(default=None, examples=["2026-11-30T10:00:00Z"])
    universe: str | None = Field(default=None, description="flavor | fragrance (Arôme / Fragrance acceptés).")
    application: str | None = None
    family_requested: str | None = None
    status: str | None = Field(
        default=None,
        description="draft, brief_validated, sample_preparing, shipped, testing, validated, ordered, expert_requested",
    )
    brief: str | None = None
    has_compatible_reference: bool | None = None
    unmet_reason: str | None = None
    recommendation_confirmed_at: str | None = None
    sample_requested_at: str | None = None
    expert_requested: bool | None = None
    sample_feedback_decision: str | None = Field(default=None, description="validate | modify")
    sample_feedback_score: float | None = Field(default=None, ge=0, le=10)
    time_to_sample_hours: float | None = Field(default=None, description="Ignoré : recalculé par le pipeline.")
    data_quality_flags: list[str] | None = Field(default=None, description="Conservés (ex. legacy_without_events).")
    excluded_from_kpi: bool | None = Field(default=None, description="true : la ligne reste exclue des KPI.")


class AnalyticsRefreshRequest(BaseModel):
    """Corps de l'application : {contract_version, exported_at, projects_fact}.

    live_projects reste accepté (alias de la première version) ; si les deux sont
    présents, projects_fact l'emporte.
    """

    contract_version: str | None = Field(default=None, examples=["1.0"])
    exported_at: str | None = Field(default=None, examples=["2026-11-30T14:02:00Z"])
    projects_fact: list[LiveProject] | None = Field(
        default=None,
        description="Lignes de l'application (source = app), fusionnées avec les 100 projets synthétiques.",
    )
    live_projects: list[LiveProject] | None = Field(
        default=None,
        description="Alias de projects_fact (première version), ignoré si projects_fact est présent.",
    )

    def app_projects(self) -> list[dict] | None:
        projects = self.projects_fact if self.projects_fact is not None else self.live_projects
        return [p.model_dump() for p in projects] if projects else None


class ProjectFact(BaseModel):
    """Une ligne de projects_fact (contrat commun Data ↔ Tech)."""

    project_id: str
    source: Literal["synthetic", "app"]
    is_synthetic: bool
    client_id: str | None
    created_at: str | None
    universe: Literal["flavor", "fragrance"] | None
    application: str | None
    family_requested: str | None
    status: str | None
    brief: str | None
    has_compatible_reference: bool
    unmet_reason: Literal["no_match", "allergen", "certification", "application", "status"] | None
    recommendation_confirmed_at: str | None
    sample_requested_at: str | None
    expert_requested: bool
    time_to_sample_hours: float | None
    sample_feedback_decision: Literal["validate", "modify"] | None
    sample_feedback_score: int | None
    data_quality_flags: list[str]
    excluded_from_kpi: bool


class FunnelStage(BaseModel):
    stage: Literal["initiated", "compatible_reference", "recommendation_confirmed", "sample_requested", "sample_validated"]
    count: int


class UnmetCell(BaseModel):
    universe: Literal["flavor", "fragrance"]
    application: str | None
    family_requested: str | None
    count: int


class FamilyCount(BaseModel):
    universe: Literal["flavor", "fragrance"]
    family_requested: str | None
    count: int


class ContractKpis(BaseModel):
    """KPI globaux au format de l'application : valeurs exactes (sans arrondi), null si le
    dénominateur vaut 0. Mêmes valeurs que kpi.global."""

    north_star: float | None
    proposal_to_sample: float | None
    median_time_to_sample_hours: float | None
    no_compatible_reference_rate: float | None
    sample_validation_rate: float | None
    funnel: list[FunnelStage]
    unmet_heatmap: list[UnmetCell]
    families_requested: list[FamilyCount]


class AnalyticsResult(BaseModel):
    contract_version: str = Field(description="Version du format d'échange (1.0).")
    generated_at: str = Field(description="Date du calcul (ISO 8601 UTC).")
    projects_fact: list[ProjectFact] = Field(description="Toutes les lignes : synthétiques + application.")
    kpis: ContractKpis
    projects: list[ProjectFact] = Field(description="Alias de projects_fact (première version).")
    kpi: dict = Field(description="Alias (première version) : KPI globaux et par univers, arrondis.")
    quality: dict = Field(description="Rapport des contrôles qualité (nombre par type et par univers).")


_analytics_snapshot: dict | None = None


def _check_analytics_token(request: Request) -> None:
    """Si ANALYTICS_TOKEN est défini, l'en-tête X-Analytics-Token doit le contenir."""
    expected = config.ANALYTICS_TOKEN
    if expected and not secrets.compare_digest(
        request.headers.get("x-analytics-token", "").encode(), expected.encode()
    ):
        raise HTTPException(status_code=401, detail="Jeton X-Analytics-Token absent ou invalide.")


@app.post(
    "/analytics/refresh",
    response_model=AnalyticsResult,
    tags=["Data Analytics"],
    dependencies=[Depends(_check_analytics_token)],
)
def analytics_refresh(request: AnalyticsRefreshRequest | None = None) -> dict:
    """Recalcule le tableau de bord : 100 projets SYNTHÉTIQUES + projets envoyés par l'application.

    Rien n'est écrit sur disque : le résultat est gardé en mémoire pour GET /analytics/snapshot.
    """
    from analytics import pipeline

    projects = request.app_projects() if request else None
    if projects is not None and len(projects) > config.MAX_REFRESH_PROJECTS:
        raise HTTPException(
            status_code=413,
            detail=f"Trop de projets : {config.MAX_REFRESH_PROJECTS} au maximum par envoi.",
        )

    global _analytics_snapshot
    _analytics_snapshot = pipeline.run_pipeline(projects)
    return _analytics_snapshot


@app.get("/analytics/snapshot", response_model=AnalyticsResult, tags=["Data Analytics"])
def analytics_snapshot() -> dict:
    """Dernier résultat calculé (calculé sur les seuls projets synthétiques s'il n'y en a pas encore)."""
    from analytics import pipeline

    global _analytics_snapshot
    if _analytics_snapshot is None:
        _analytics_snapshot = pipeline.run_pipeline()
    return _analytics_snapshot


# ---------------------------------------------------------------------------
# Agent de qualification du brief (agent.py) : questions précises, justifiées par les
# données, jusqu'aux recommandations ou à un expert. Déterministe, sans LLM.
# ---------------------------------------------------------------------------

AGENT_PRECOMPILE_PATH = config.BASE_DIR / "data" / "agent" / "agent_precompile.json"


class AgentRequest(BaseModel):
    brief: str = Field(
        default="",
        description="Brief libre du client (facultatif) : il pré-remplit les réponses déjà données.",
        examples=["Je cherche un arôme vanille pour un yaourt bio"],
    )
    universe: Literal["flavor", "fragrance"] | None = Field(
        default=None, description="Univers, s'il est déjà connu (sinon l'agent le demande)."
    )
    application: str | None = Field(
        default=None,
        description=(
            "Produit fini : une famille de l'application (« Produit laitier », « Lessive ou entretien »…) "
            "ou « autre:<application du catalogue> » (« autre:chips »). Sinon l'agent le demande."
        ),
        examples=["Produit laitier"],
    )
    answers: dict[str, str] = Field(
        default_factory=dict,
        description="Réponses déjà données : clé de la question (« key ») -> valeur de l'option (« value »).",
        examples=[{"profil": "Gourmand", "procede": "chaleur"}],
    )
    lang: Literal["fr", "en", "de"] = Field(
        default="fr",
        description="Langue des textes (questions, options, explications). Les clés et valeurs ne changent pas.",
    )


@app.post("/agent/next", tags=["Agent"])
def agent_next(request: AgentRequest) -> dict:
    """Prochaine étape de la conversation : une question (avec le pourquoi et le nombre de
    références par option), ou le résultat (recommandations vérifiées, ou expert)."""
    # Le brief peut déjà donner l'univers et le produit fini : on le lit avant de valider
    # les réponses (sinon des réponses valides seraient refusées faute d'univers).
    universe, application = request.universe, request.application
    if request.brief:
        parsed = agent.parse_brief(request.brief)
        universe = universe or parsed["universe"]
        application = application or parsed["application"]
    errors = agent.answer_errors(universe, application, request.answers)
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    return agent.step(request.universe, request.application, request.answers, request.brief, request.lang)


@app.get("/agent/precompile", tags=["Agent"])
def agent_precompile() -> dict:
    """L'agent complet précompilé (toutes les questions et tous les résultats, en français,
    anglais et allemand), à parcourir sans appel réseau : voir docs/AGENT.md."""
    if not AGENT_PRECOMPILE_PATH.exists():
        raise HTTPException(status_code=404, detail="Lancer python precompile_agent.py.")
    return json.loads(AGENT_PRECOMPILE_PATH.read_text(encoding="utf-8"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("api:app", host="0.0.0.0", port=8000, reload=False)