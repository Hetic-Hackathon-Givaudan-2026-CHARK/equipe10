"""Mode léger (hébergement gratuit) et protections de l'API publique."""

import json
from pathlib import Path

import pytest

import config
import light_search
import rerank

EVAL_DIR = Path(__file__).resolve().parents[1] / "data" / "eval"


@pytest.fixture
def light(client, monkeypatch):
    monkeypatch.setattr(config, "LIGHT_MODE", True)
    return client


def test_health_mode_leger(light):
    body = light.get("/health").json()
    assert body["status"] == "ok" and body["mode"] == "light"
    assert body["indexed_documents"] == 123
    # Aucun chemin de fichier du serveur n'est exposé.
    assert not any("path" in key for key in body)


def test_search_meme_format(light):
    sources = light.post("/search", json={"question": "arôme mangue boisson protéinée"}).json()
    assert len(sources) == 4
    assert set(sources[0]) == {"section", "doc_id", "document_type", "domain", "text", "score", "metadata", "rank_score"}
    assert sources[0]["doc_id"] == "product_PR-001"
    assert sources[0]["metadata"]["application_families"] == "Boisson protéinée, Produit laitier"


def test_search_reference_exacte_et_cloisonnement(light):
    sources = light.post("/search", json={"question": "Quel est le statut de la commande ORD-2026-007 ?"}).json()
    assert sources[0]["doc_id"] == "order_ORD-2026-007"
    assert sources[0]["metadata"]["client_id"] == "CL-004"
    for domain in ("fragrance", "dairy_aroma"):
        found = light.post("/search", json={"question": "produit floral fruité", "domain": domain, "top_k": 10}).json()
        assert {s["domain"] for s in found} <= {domain, "shared"}


def test_ask_sans_llm(light):
    direct = light.post("/ask", json={"question": "Quel est le statut de la commande ORD-2026-007 ?"}).json()
    assert direct["answer_source"] == "donnees" and "Expédiée" in direct["answer"]
    vague = light.post("/ask", json={"question": "Je cherche un arôme frais"}).json()
    assert "produit fini" in vague["answer"]
    open_question = light.post("/ask", json={"question": "Je cherche un arôme mangue pour une boisson protéinée"}).json()
    assert open_question["answer"].startswith("Mode léger")
    assert "FLV-201" in open_question["answer"] and open_question["sources"]


def test_qualite_de_recherche_mode_leger():
    # Même mesure que baseline_tfidf.py --rerank : le mode léger reste au-dessus du seuil.
    cases = json.loads((EVAL_DIR / "reference_cases.json").read_text(encoding="utf-8"))
    hits = total = 0
    for case in cases:
        if case["expect_refusal"]:
            continue
        candidates = [
            {"doc_id": m["doc_id"], "document_type": m["document_type"], "text": d, "score": s}
            for d, m, s in light_search.query(case["question"], config.TOP_K * rerank.CANDIDATE_FACTOR)
        ]
        retrieved = [c["doc_id"] for c in rerank.rerank(case["question"], candidates, config.TOP_K)]
        hits += any(d in case["expected_doc_ids"] for d in retrieved)
        total += 1
    assert hits / total >= 0.90


def test_jeton_analytics(client, monkeypatch):
    monkeypatch.setattr(config, "ANALYTICS_TOKEN", "secret-de-test")
    assert client.post("/analytics/refresh").status_code == 401
    assert client.post("/analytics/refresh", headers={"X-Analytics-Token": "faux"}).status_code == 401
    assert client.post("/analytics/refresh", headers={"X-Analytics-Token": "secret-de-test"}).status_code == 200
    # La lecture reste libre.
    assert client.get("/analytics/snapshot").status_code == 200


def test_sans_jeton_configure_rien_ne_change(client, monkeypatch):
    monkeypatch.setattr(config, "ANALYTICS_TOKEN", "")
    assert client.post("/analytics/refresh").status_code == 200


def test_nombre_de_projets_limite(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_REFRESH_PROJECTS", 2)
    body = {"projects_fact": [{"project_id": f"app-{i}"} for i in range(3)]}
    assert client.post("/analytics/refresh", json=body).status_code == 413


def test_limite_de_requetes(client, monkeypatch):
    import api

    monkeypatch.setattr(config, "RATE_LIMIT_PER_MINUTE", 3)
    api._requests_by_client.clear()
    headers = {"X-Forwarded-For": "203.0.113.7"}
    codes = [client.get("/demo/ping", headers=headers).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    # Une autre adresse n'est pas bloquée.
    assert client.get("/demo/ping", headers={"X-Forwarded-For": "203.0.113.8"}).status_code == 200
    # Inventer une adresse en tête de l'en-tête ne contourne pas la limite : seule compte
    # la dernière, ajoutée par le proxy de l'hébergeur.
    spoofed = {"X-Forwarded-For": "198.51.100.1, 203.0.113.7"}
    assert client.get("/demo/ping", headers=spoofed).status_code == 429
    api._requests_by_client.clear()


@pytest.mark.parametrize("client_id", ["CL-001", "CL-002"])
def test_cloisonnement_par_client_mode_leger(light, client_id):
    for question, top_k in (("Quel est le statut de la commande ORD-2026-007 ?", 4),
                            ("commandes échantillons projets clients livraison retour", 20)):
        sources = light.post("/search", json={"question": question, "top_k": top_k, "client_id": client_id}).json()
        assert sources
        assert not [s for s in sources if s["document_type"] in {"client", "project", "sample", "order"}
                    and s["metadata"].get("client_id") != client_id]
    hits = light_search.query("commandes livraison", 40, "all", client_id)
    assert len(hits) == 40


def test_conversation_mode_leger(light):
    # Cas donné par l'équipe Tech : le brief de la conversation retrouve Fraise des Bois en tête.
    body = light.post("/ask", json={"question": "pour un yaourt",
                                    "history": [{"role": "user", "content": "un arôme fraise"}]}).json()
    assert body["brief"] == "un arôme fraise pour un yaourt"
    assert body["sources"][0]["doc_id"] == "product_PR-004"
