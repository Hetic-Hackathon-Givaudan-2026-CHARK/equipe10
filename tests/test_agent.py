"""Agent de qualification du brief (agent.py) et sa version précompilée."""

import json
import re
from pathlib import Path

import pytest

import agent
import app_applications
import generate_dataset
import precompile_agent

ROOT = Path(__file__).resolve().parents[1]
UNMET_REASONS = {"no_match", "allergen", "certification", "application", "status"}


def _walk():
    """Toutes les conversations possibles : (univers, produit fini, réponses, étape finale)."""
    finals = []

    def visit(universe, application, answers, depth):
        node = agent.step(universe, application, answers)
        if node["type"] != "question":
            finals.append((universe, application, answers, node))
            return
        assert depth <= agent.MAX_QUESTIONS + 3, "conversation trop longue"
        for option in node["options"]:
            if node["key"] == "univers":
                visit(option["value"], None, {}, depth + 1)
            elif node["key"] == "application":
                visit(universe, option["value"], {}, depth + 1)
            else:
                visit(universe, application, {**answers, node["key"]: option["value"]}, depth + 1)

    visit(None, None, {}, 0)
    return finals


@pytest.fixture(scope="module")
def finals():
    return _walk()


# --- Données sur lesquelles reposent les questions ---

def test_chaque_retouche_d_echantillon_est_rattachee_a_une_question():
    reworked = {s["sample_id"] for s in generate_dataset.samples if s["decision"] == "À modifier"}
    assert reworked == set(agent.REWORK_CAUSES)
    assert all(set(keys) <= set(agent.QUESTION_BY_KEY) for keys in agent.REWORK_CAUSES.values())


def test_allergenes_du_catalogue_conformes_a_la_reglementation_ue():
    ref = agent.allergen_reference()
    assert len(ref["alimentaires"]["liste"]) == 14 and len(ref["parfumants"]["liste"]) == 26
    fragrance_names = {agent.plain(a["fr"]) for a in ref["parfumants"]["liste"]}
    food_ids = [a["id"] for a in ref["alimentaires"]["liste"]]
    for product in agent.products().values():
        text = agent.plain(product["allergens"])
        if text.startswith("aucun"):
            continue
        if product["universe"] == "fragrance":
            assert {a.strip() for a in text.split(",")} <= fragrance_names, product["product_id"]
        else:
            assert any(agent.contains_food_allergen(product, a) for a in food_ids), product["product_id"]


# --- Comportement de la conversation ---

def test_premieres_questions():
    first = agent.step()
    assert first["key"] == "univers" and {o["value"] for o in first["options"]} == {"flavor", "fragrance"}
    application = agent.step("flavor")
    assert application["key"] == "application"
    labels = [o["value"] for o in application["options"]]
    assert labels[:4] == [label for label, _ in app_applications.APP_FAMILIES["flavor"]]
    assert labels[-1] == agent.OTHER


def test_questions_justifiees_et_toujours_une_porte_de_sortie(finals):
    seen = 0
    for universe in agent.UNIVERSE_LABELS:
        for application in agent.step(universe)["options"]:
            node = agent.step(universe, application["value"] if application["value"] != agent.OTHER else "autre:chips"
                              if universe == "flavor" else "autre:shampooing")
            if node["type"] != "question":
                continue
            seen += 1
            assert node["why"] and len(node["options"]) >= 2
            if node["key"] != "masquant":
                assert node["options"][-1]["value"] == agent.ANY
            for option in node["options"]:
                assert option["expert"] == (option["count"] == 0)
    assert seen >= 8


def test_jamais_plus_de_trois_questions(finals):
    for _, _, answers, _ in finals:
        assert len([k for k in answers if k in agent.QUESTION_BY_KEY]) <= agent.MAX_QUESTIONS


def test_aucune_recommandation_ne_viole_un_critere(finals):
    """Vérification exhaustive : chaque produit proposé respecte toutes les réponses."""
    results = 0
    for universe, application, answers, node in finals:
        if node["type"] != "result":
            continue
        results += 1
        ctx = {"universe": universe, "application": application, "lang": "fr"}
        allowed = {p["product_id"] for p in agent.candidates_for(universe, application)}
        pool = [p for p in agent.products().values() if p["universe"] == universe]
        assert 1 <= len(node["recommendations"]) <= agent.MAX_RESULTS
        for rec in node["recommendations"]:
            product = agent.products()[rec["product_id"]]
            assert rec["product_id"] in allowed and not agent.is_complement(product)
            for key, value in answers.items():
                option = next(o for o in agent.QUESTION_BY_KEY[key].options(pool, ctx) if o.value == value)
                assert option.match is None or option.match(product), (rec["product_id"], key, value)
        assert ("complement" in node) == (answers.get("masquant") == "oui")
    assert results > 100


def test_expert_avec_raison_et_alternative(finals):
    experts = [node for *_, node in finals if node["type"] == "expert"]
    assert experts
    for node in experts:
        assert node["unmet_reason"] in UNMET_REASONS
        for alternative in node["alternatives"]:
            assert alternative["product_id"] in agent.products()


def test_les_references_disponibles_passent_en_premier(finals):
    for *_, node in finals:
        if node["type"] == "result":
            orderable = [rec["orderable"] for rec in node["recommendations"]]
            assert orderable == sorted(orderable, reverse=True)


def test_qualification_de_l_echantillon():
    unknown = agent.step("flavor", "Boisson protéinée", {"profil": agent.ANY, "masquant": "non", "procede": "chaleur"})
    assert unknown["type"] == "result" and not unknown["qualification"]["qualified"]
    precise = agent.step("flavor", "Boisson protéinée", {"profil": "Fruité", "masquant": "oui", "procede": "chaleur"})
    assert precise["qualification"]["qualified"]
    assert precise["complement"]["reference"] == "FLV-214"
    assert "2 kg" in precise["sample"]["policy"]


def test_brief_libre_pre_remplit_les_reponses():
    parsed = agent.parse_brief("Je cherche un arôme vanille pour un yaourt bio sans lactose")
    assert parsed["universe"] == "flavor" and parsed["application"] == "Produit laitier"
    assert parsed["answers"] == {"allergenes": "lait", "certification": "bio", "profil": "Gourmand"}
    lessive = agent.parse_brief("Un parfum longue tenue pour une lessive vendue en Allemagne")
    assert lessive["application"] == "Lessive ou entretien"
    assert lessive["answers"] == {"intensite": "forte", "marche": "Allemagne"}
    other = agent.parse_brief("Un arôme fumé pour des chips")
    assert other["application"] == "autre:chips"


def test_brief_impossible_mene_a_un_expert_avec_alternative():
    node = agent.step(brief="Je cherche un arôme vanille pour un yaourt bio sans lactose")
    assert node["type"] == "expert"
    assert node["alternatives"][0]["reference"] == "FLV-208"


def test_reponse_invalide_signalee():
    assert agent.answer_errors("flavor", "Produit laitier", {"profil": "Fonctionnel"})
    assert agent.answer_errors("flavor", "Produit laitier", {"inconnue": "x"})
    assert not agent.answer_errors("flavor", "Produit laitier", {"profil": "Gourmand", "procede": agent.ANY})


# --- Version précompilée ---

def test_precompile_a_jour():
    committed = json.loads((ROOT / "data" / "agent" / "agent_precompile.json").read_text(encoding="utf-8"))
    fresh = precompile_agent.build()
    assert precompile_agent.strip_generated(committed) == precompile_agent.strip_generated(fresh), \
        "Lancer python precompile_agent.py"


def test_precompile_parcourable():
    data = json.loads((ROOT / "data" / "agent" / "agent_precompile.json").read_text(encoding="utf-8"))
    nodes = data["nodes"]
    assert data["root"] in nodes
    for node in nodes.values():
        if node["type"] == "question":
            assert all(option["next"] in nodes for option in node["options"])
    for universe, entry in data["entries"].items():
        assert entry["application_question"] in nodes
        assert all(node_id in nodes for node_id in entry["by_application"].values())
    for sheet in data["products"].values():
        assert sheet["pitch"] and sheet["pitch_source"] in {"fiche", "llm"}
        if sheet["pitch_source"] == "llm":
            assert not re.search(r"\d", sheet["pitch"])


# --- API ---

def test_api_agent(client):
    first = client.post("/agent/next", json={}).json()
    assert first["key"] == "univers"
    step = client.post("/agent/next", json={"brief": "Je cherche un arôme mangue pour une boisson protéinée"}).json()
    assert step["type"] == "question" and step["key"] == "masquant"
    bad = client.post("/agent/next", json={"universe": "flavor", "application": "Produit laitier",
                                           "answers": {"profil": "Bizarre"}})
    assert bad.status_code == 422
    full = client.get("/agent/precompile").json()
    assert full["root"] in full["nodes"]


# --- Profil sensoriel (curseurs et radar de l'application) ---

def test_profil_sensoriel_complet():
    for product in agent.products().values():
        sensory = product["sensory"]
        assert set(sensory) == set(agent.SENSORY_AXES)
        if agent.is_complement(product):
            assert all(v is None for v in sensory.values())
            continue
        assert sensory["fraicheur_chaleur"] in (0, 50, 100) and sensory["sucrosite"] in (0, 50, 100)
        flavor = product["universe"] == "flavor"
        assert (sensory["acidite"] is not None) == flavor and (sensory["amertume"] is not None) == flavor
        assert product["sensory_note"]


def test_question_de_sucrosite():
    node = agent.step("fragrance", "Savon ou gel douche", {"profil": agent.ANY})
    keys = [node["key"]]
    assert "sucrosite" in agent.QUESTION_BY_KEY and agent.REWORK_CAUSES["SMP-011"] == ("sucrosite",)
    sweet = agent.step("fragrance", "Bougie ou parfum d’ambiance", {"sucrosite": "100"})
    assert sweet["type"] in {"question", "result"}
    assert keys


# --- Langues ---

FRENCH_MARKERS = re.compile(r"\b(votre|vous|pour|référence|échantillon|produit fini|à déclarer|peu importe)\b",
                            re.IGNORECASE)


def _texts(node):
    yield node.get("question", ""), node.get("why", ""), node.get("summary", ""), node.get("message", "")
    for option in node.get("options", []):
        yield (option["label"],)
    for rec in node.get("recommendations", []):
        yield (rec["explanation"], *rec["warnings"], *(c["label"] + " " + c["detail"] for c in rec["checks"]))
    for alt in node.get("alternatives", []):
        yield (alt["text"],)


@pytest.mark.parametrize("lang", ["en", "de"])
def test_traductions_completes_sans_francais(lang):
    data = json.loads((ROOT / "data" / "agent" / "agent_precompile.json").read_text(encoding="utf-8"))
    nodes = data["translations"][lang]
    assert nodes.keys() == data["nodes"].keys()
    for node_id, node in nodes.items():
        french = data["nodes"][node_id]
        assert node["type"] == french["type"]
        assert [o["value"] for o in node.get("options", [])] == [o["value"] for o in french.get("options", [])]
        for group in _texts(node):
            for text in group:
                assert not FRENCH_MARKERS.search(text), (lang, node_id, text)


def test_textes_du_catalogue_tous_traduits():
    from agent_i18n import catalogue, product_text

    fields = ("family", "profile", "stability", "applications", "allergens", "certifications",
              "naturalness", "intensity", "markets", "dosage", "status")
    for product in agent.products().values():
        for field in fields:
            for lang in ("en", "de"):
                assert product_text(lang, field, product), (product["product_id"], field, lang)
    data = catalogue()
    for sample_id in agent.REWORK_CAUSES:
        assert data["feedback"][sample_id]["en"] and data["feedback"][sample_id]["de"]


@pytest.mark.parametrize("brief, application, answers", [
    ("A vanilla flavour for an organic yogurt, lactose-free", "Produit laitier",
     {"allergenes": "lait", "certification": "bio", "profil": "Gourmand"}),
    ("Ein Vanillearoma für einen Bio-Joghurt, laktosefrei", "Produit laitier",
     {"allergenes": "lait", "certification": "bio", "profil": "Gourmand"}),
    ("A long-lasting fragrance for a laundry detergent sold in Germany", "Lessive ou entretien",
     {"intensite": "forte", "marche": "Allemagne"}),
    ("Ein Duft für Kerzen ohne Allergene", "Bougie ou parfum d’ambiance", {"allergenes": "aucun_declare"}),
    ("Ein Erdbeeraroma für Joghurt", "Produit laitier", {"profil": "Fruité"}),
    ("A fresh scent for face care, for sensitive skin", "Soin du visage",
     {"allergenes": "aucun_declare", "profil": "Frais"}),
])
def test_brief_en_anglais_et_en_allemand(brief, application, answers):
    parsed = agent.parse_brief(brief)
    assert parsed["application"] == application and parsed["answers"] == answers


def test_fraise_n_est_pas_le_profil_frais():
    assert agent.parse_brief("Un arôme fraise pour yaourt")["answers"] == {"profil": "Fruité"}
    assert agent.parse_brief("un parfum frais pour une lessive")["answers"] == {"profil": "Frais"}
    assert agent.parse_brief("une note fraîche pour un gel douche")["answers"] == {"profil": "Frais"}


def test_api_agent_en_anglais(client):
    node = client.post("/agent/next", json={"universe": "flavor", "lang": "en"}).json()
    assert node["question"] == "Which finished product is your flavour for?"
    assert client.post("/agent/next", json={"lang": "it"}).status_code == 422


def test_api_brief_et_reponses_ensemble(client):
    # Le brief donne l'univers : les réponses suivantes sont acceptées sans le répéter.
    body = {"brief": "Je cherche un arôme mangue pour une boisson protéinée", "answers": {"masquant": "oui"}}
    response = client.post("/agent/next", json=body)
    assert response.status_code == 200 and response.json()["type"] in {"question", "result", "expert"}


# --- Règles de lecture du brief livrées à l'application (brief_cues) ---

BRIEF_MASQUANT = "Je cherche un arôme fruité pour une boisson protéinée pasteurisée, avec un masquant pour l'arrière-goût de protéine"


def test_brief_avec_masquant_ne_repose_pas_la_question():
    parsed = agent.parse_brief(BRIEF_MASQUANT)
    assert parsed["answers"] == {"masquant": "oui", "procede": "chaleur", "profil": "Fruité"}
    node = agent.step(brief=BRIEF_MASQUANT)
    assert node.get("key") != "masquant"
    assert agent.parse_brief("A mango protein shake, no masking agent needed")["answers"]["masquant"] == "non"
    assert agent.parse_brief("Ein Proteinshake mit Maskierer gegen Nachgeschmack")["answers"]["masquant"] == "oui"


def test_amertume_n_est_pas_un_ingredient():
    answers = agent.parse_brief("Quel arôme utiliser pour masquer l'amertume des protéines dans un shake ?")["answers"]
    assert "profil" not in answers


def test_regles_compatibles_javascript():
    cues = agent.brief_cues()
    for rule in cues["rules"]:
        re.compile(rule["pattern"])
        # Ni groupe nommé Python, ni syntaxe propre à Python.
        assert "(?P" not in rule["pattern"] and "(?#" not in rule["pattern"], rule
        assert rule["universes"] and set(rule["universes"]) <= {"flavor", "fragrance", "unknown"}


def test_regles_donnent_les_reponses_du_pack():
    # Chaque valeur pré-remplie est une option qui existe dans le pack pour cette question.
    pool = {u: [p for p in agent.products().values() if p["universe"] == u and not agent.is_complement(p)]
            for u in ("flavor", "fragrance")}
    for rule in agent.brief_cues()["rules"]:
        question = agent.QUESTION_BY_KEY[rule["key"]]
        for universe in rule["universes"]:
            if universe == "unknown":
                continue
            # Options de la question pour au moins un produit fini de cet univers.
            values = set()
            for application in [o["value"] for o in agent.application_options(universe)] + ["autre:chips"]:
                ctx = {"universe": universe, "application": application, "lang": "fr"}
                values |= {o.value for o in question.options(pool[universe], ctx)}
            assert rule["value"] in values, (rule["key"], rule["value"], universe)


def test_reponse_du_brief_invalide_pour_le_produit_ignoree():
    # « stévia » donne procede=edulcorants, qui n'est pas une option pour une boisson protéinée :
    # la question est posée normalement, pas d'orientation expert à tort.
    node = agent.step(brief="Une boisson protéinée à la mangue avec stévia")
    assert node["type"] != "expert"


def test_regles_compatibles_javascript_mode_unicode():
    # Avec le drapeau « u » de JavaScript, « \- », « \  » ou « \' » sont des erreurs.
    for rule in agent.brief_cues()["rules"]:
        assert not re.search(r"\[- ']", rule["pattern"]), rule["pattern"]
