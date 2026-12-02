"""Brief trop vague : /ask demande le produit fini avant de recommander."""

import json
from pathlib import Path

import pytest

import clarify

EVAL_DIR = Path(__file__).resolve().parents[1] / "data" / "eval"


def _eval_questions() -> list[str]:
    questions = []
    for name in ("reference_cases.json", "unseen_cases.json"):
        data = json.loads((EVAL_DIR / name).read_text(encoding="utf-8"))
        cases = data if isinstance(data, list) else data["cases"]
        questions += [case["question"] for case in cases]
    return questions


def test_aucun_cas_d_evaluation_n_est_concerne():
    # Les 40 cas mesurés (30 de référence + 10 inédits) gardent leur chemin habituel.
    questions = _eval_questions()
    assert len(questions) == 40
    assert [q for q in questions if clarify.clarification(q)] == []


@pytest.mark.parametrize("question, expected", [
    ("Je cherche un arôme frais", "le bon arôme"),
    ("Quel arôme vanille proposez-vous ?", "le bon arôme"),
    ("I am looking for a fresh flavour", "le bon arôme"),
    ("Avez-vous une fragrance florale ?", "la bonne fragrance"),
    ("Je cherche un produit frais", "Un arôme pour un produit alimentaire"),
    ("Je veux quelque chose de doux", "ou une fragrance pour un produit parfumé"),
])
def test_brief_vague_question_de_relance(question, expected):
    answer = clarify.clarification(question)
    assert answer is not None and expected in answer
    assert "produit fini" in answer


@pytest.mark.parametrize("question", [
    "Je cherche un arôme frais pour un chewing-gum",
    "Je cherche un parfum frais pour une lessive",
    "Je cherche un arôme frais pour du thé glacé",
    "Avez-vous un arôme pour une boisson ?",
    "Avez-vous Menthe Glaciale ?",
    "Je cherche l'arôme FLV-210",
    "Où en est le projet PJ-003 ?",
    "Quel est le prix de votre arôme banane ?",
])
def test_brief_precis_ou_autre_question_inchange(question):
    assert clarify.clarification(question) is None


def test_le_domaine_choisi_fixe_l_univers():
    assert "la bonne fragrance" in clarify.clarification("Je cherche quelque chose de frais", "fragrance")
    assert "le bon arôme" in clarify.clarification("Je cherche quelque chose de frais", "dairy_aroma")


def test_relance_construite_par_l_agent():
    # Même question que l'agent de qualification : familles de l'application, nombre de
    # références au catalogue pour chacune, et la raison de la question.
    import agent

    answer = clarify.clarification("Je cherche un arôme frais")
    node = agent.step("flavor")
    for option in node["options"]:
        if option["value"] != agent.OTHER:
            assert f"{option['label'].lower()} ({option['count']} référence" in answer
    assert node["why"] in answer
    assert "un autre produit (" in answer


def test_ask_brief_vague_sans_llm(client):
    body = client.post("/ask", json={"question": "Je cherche un arôme frais"}).json()
    assert body["answer_source"] == "donnees"
    assert "produit fini" in body["answer"] and body["sources"]


def test_ask_brief_precis_passe_par_le_llm(client):
    body = client.post("/ask", json={"question": "Je cherche un arôme frais pour un chewing-gum"}).json()
    assert body["answer_source"] == "llm"
