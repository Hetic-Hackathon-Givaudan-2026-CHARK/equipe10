"""Tests de compréhension et de pertinence (rapport d'équipe du 3 décembre).

Protocole du rapport : l'agent reçoit le brief seul ; à chaque question posée, on répond
« peu_importe ». On mesure ce que l'agent comprend du brief. Le chatbot est testé par
POST /search en mode léger (TF-IDF), comme dans le rapport. Références vérifiables dans
data/raw/products.csv.
"""

import pytest

import agent
import config

BRIEFS = {
    "1": "Je cherche un arôme fruité pour une boisson protéinée pasteurisée, avec un masquant pour l'arrière-goût de protéine",
    "2a": "Pour notre shake protéiné, il nous faut un goût de fruit qui cache le goût de la protéine ; la boisson est pasteurisée",
    "2b": "A fruity flavour for a pasteurised protein shake, masking the protein aftertaste",
    "3": "Je cherche un arôme pour des chips au barbecue",
    "4": "Je cherche un parfum coco pour une crème solaire",
    "5": "Je cherche un arôme vanille pour un yaourt bio sans lactose",
    "6a": "Je cherche une fragrance fraîche pour une lessive",
    "6b": "Je cherche une fragrance propre pour une lessive",
}
FRESH_LAUNDRY = {"FRG-105", "FRG-106", "FRG-114"}


def run_agent(brief):
    """Le protocole du rapport : peu_importe à chaque question posée."""
    answers, asked = {}, []
    while True:
        node = agent.step(brief=brief, answers=answers)
        if node["type"] != "question":
            return node, asked
        assert node["key"] not in asked, "question reposée"
        asked.append(node["key"])
        answers[node["key"]] = agent.ANY


@pytest.fixture
def search(client, monkeypatch):
    monkeypatch.setattr(config, "LIGHT_MODE", True)

    def run(brief, top_k=4):
        sources = client.post("/search", json={"question": brief, "top_k": top_k}).json()
        return [s["metadata"].get("reference") for s in sources]
    return run


@pytest.mark.parametrize("key", ["1", "2a", "2b"])
def test_1_et_2_boisson_proteinee_fruitee_et_reformulations(key):
    parsed = agent.parse_brief(BRIEFS[key])
    assert parsed["application"] == "Boisson protéinée"
    assert parsed["answers"] == {"masquant": "oui", "procede": "chaleur", "profil": "Fruité"}
    node, asked = run_agent(BRIEFS[key])
    assert asked == []  # le masquant n'est pas redemandé
    assert node["type"] == "result" and [r["reference"] for r in node["recommendations"]] == ["FLV-201"]
    assert node["complement"]["reference"] == "FLV-214"
    assert node["qualification"]["qualified"]


@pytest.mark.parametrize("key", ["1", "2a"])
def test_1_et_2a_chatbot_trouve_l_arome_et_le_masquant(search, key):
    refs = search(BRIEFS[key])
    assert refs[0] == "FLV-201" and "FLV-214" in refs


def test_2b_chatbot_anglais_trouve_l_arome(search):
    assert search(BRIEFS["2b"])[0] == "FLV-201"


def test_3_chips_barbecue(search):
    parsed = agent.parse_brief(BRIEFS["3"])
    assert parsed["application"] == "autre:chips" and parsed["answers"]["profil"] == "Salé"
    node, _ = run_agent(BRIEFS["3"])
    assert [r["reference"] for r in node["recommendations"]] == ["FLV-216"]
    assert search(BRIEFS["3"])[0] == "FLV-216"


def test_4_parfum_coco_creme_solaire(search):
    node, _ = run_agent(BRIEFS["4"])
    assert [r["reference"] for r in node["recommendations"]] == ["FRG-112"]
    assert search(BRIEFS["4"])[0] == "FRG-112"


def test_5_contrainte_impossible_orientation_expert(search):
    node, asked = run_agent(BRIEFS["5"])
    assert node["type"] == "expert" and asked == []
    assert node["alternatives"][0]["reference"] == "FLV-208"
    # FLV-203 contient du lait (support lacté) et n'est pas bio : jamais en tête.
    assert search(BRIEFS["5"])[0] != "FLV-203"


def test_6a_lessive_fraiche_pas_d_expert_a_tort(search):
    node, asked = run_agent(BRIEFS["6a"])
    assert node["type"] == "result" and "profil" in asked
    refs = [r["reference"] for r in node["recommendations"]]
    assert set(refs) & FRESH_LAUNDRY
    # Les références à la senteur fraîche passent devant (profil sensoriel).
    first = agent.products()[node["recommendations"][0]["product_id"]]
    assert first["sensory"]["fraicheur_chaleur"] == 0
    assert set(search(BRIEFS["6a"])) & FRESH_LAUNDRY


def test_6b_lessive_propre(search):
    node, _ = run_agent(BRIEFS["6b"])
    assert [r["reference"] for r in node["recommendations"]] == ["FRG-105"]
    assert search(BRIEFS["6b"])[0] == "FRG-105"


def test_masquant_accepte_peu_importe():
    node = agent.step("flavor", "Boisson protéinée")
    assert node["key"] == "masquant" and agent.ANY in [o["value"] for o in node["options"]]


# --- Produit cité (capture du 3 décembre : « proche de Pêche Abricot FLV-208 ») ---

PROCHE = "Je cherche quelque chose de proche de Pêche Abricot FLV-208."


def test_produit_cite_donne_le_profil_et_l_univers():
    parsed = agent.parse_brief(PROCHE)
    assert parsed["universe"] == "flavor" and parsed["answers"]["profil"] == "Fruité"
    assert any("flv-208" in r["pattern"] and r["value"] == "Fruité" for r in agent.brief_cues()["rules"])


def test_produit_cite_pas_de_question_de_profil():
    for application, first in (("Biscuit ou confiserie", "FLV-204"), ("Produit laitier", "FLV-208")):
        answers, asked = {}, []
        while True:
            node = agent.step("flavor", application, answers, brief=PROCHE)
            if node["type"] != "question":
                break
            asked.append(node["key"])
            answers[node["key"]] = agent.ANY
        assert "profil" not in asked, application
        # Le produit cité d'abord s'il convient, sinon le plus proche au goût.
        assert node["recommendations"][0]["reference"] == first, application
