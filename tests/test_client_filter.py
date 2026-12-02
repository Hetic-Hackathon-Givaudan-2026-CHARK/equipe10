"""Cloisonnement par client de /search et /ask (client_id, hackathon-app#31)."""

import pytest

CLIENT_TYPES = {"client", "project", "sample", "order"}
ORDER_QUESTION = "Quel est le statut de la commande ORD-2026-007 ?"
BROAD_QUESTION = "commandes échantillons projets clients livraison retour"


def _foreign(sources, client_id):
    return [s for s in sources
            if s["document_type"] in CLIENT_TYPES and s["metadata"].get("client_id") != client_id]


@pytest.mark.parametrize("client_id", ["CL-001", "CL-002"])
@pytest.mark.parametrize("question, top_k", [(ORDER_QUESTION, 4), (BROAD_QUESTION, 20)])
def test_search_ne_renvoie_que_les_documents_du_client(client, client_id, question, top_k):
    sources = client.post("/search", json={"question": question, "top_k": top_k, "client_id": client_id}).json()
    assert sources and not _foreign(sources, client_id)


def test_sans_client_id_aucun_filtre(client, indexed):
    body = {"question": BROAD_QUESTION, "top_k": 20}
    sources = client.post("/search", json=body).json()
    # Non-régression : même résultat qu'un appel sans le paramètre, et des documents de
    # plusieurs clients remontent comme avant.
    assert [s["doc_id"] for s in sources] == [s.doc_id for s in indexed.retrieve(BROAD_QUESTION, 20)]
    owners = {s["metadata"].get("client_id") for s in sources if s["document_type"] in CLIENT_TYPES}
    assert len(owners) > 1


def test_filtre_avant_top_k(client):
    sources = client.post("/search", json={"question": BROAD_QUESTION, "top_k": 10, "client_id": "CL-002"}).json()
    assert len(sources) == 10 and not _foreign(sources, "CL-002")


def test_domaine_et_client_combines(client):
    sources = client.post("/search", json={"question": BROAD_QUESTION, "top_k": 20,
                                           "domain": "fragrance", "client_id": "CL-001"}).json()
    assert sources and not _foreign(sources, "CL-001")
    assert {s["domain"] for s in sources} <= {"fragrance", "shared"}


@pytest.mark.parametrize("route", ["/search", "/ask"])
def test_client_inconnu_ou_format_invalide(client, route):
    unknown = client.post(route, json={"question": BROAD_QUESTION, "top_k": 20, "client_id": "CL-999"})
    assert unknown.status_code == 200
    sources = unknown.json() if route == "/search" else unknown.json()["sources"]
    assert not [s for s in sources if s["document_type"] in CLIENT_TYPES]
    assert client.post(route, json={"question": BROAD_QUESTION, "client_id": "Léa"}).status_code == 422


def test_ask_commande_cloisonnee(client):
    own = client.post("/ask", json={"question": ORDER_QUESTION, "client_id": "CL-004"}).json()
    assert own["answer_source"] == "donnees" and "Expédiée" in own["answer"]
    refusal = "Je ne trouve pas cette commande dans votre compte."
    for question in (ORDER_QUESTION, "Quel est le statut de la commande ORD-2099-999 ?",
                     "Où en est la commande CMD-2026-002 ?"):
        body = client.post("/ask", json={"question": question, "client_id": "CL-001"}).json()
        assert body["answer"] == refusal
        assert not _foreign(body["sources"], "CL-001")
