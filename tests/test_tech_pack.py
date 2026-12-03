"""Pack de données livré à l'application Tech (data/export/chark_data_pack.json).

Le pack est calculé avec la version complète (Ollama) : la CI vérifie qu'il est
cohérent avec le code et les données, pas qu'il est recalculable sans modèle.
"""

import json
from pathlib import Path

import export_tech_pack
import precompile_agent

ROOT = Path(__file__).resolve().parents[1]
PACK = json.loads((ROOT / "data" / "export" / "chark_data_pack.json").read_text(encoding="utf-8"))
SOURCE_FIELDS = {"section", "doc_id", "document_type", "domain", "text", "score", "metadata", "rank_score"}


def test_resultats_au_format_de_search():
    # L'application peut traiter une entrée du cache exactement comme une réponse de /search.
    assert PACK["search_cache"]
    for entry in PACK["search_cache"]:
        assert entry["domain"] in {"dairy_aroma", "fragrance"}
        assert entry["keywords"] == export_tech_pack.keywords(entry["brief"])
        assert 1 <= len(entry["sources"]) <= export_tech_pack.TOP_K
        for source in entry["sources"]:
            assert set(source) == SOURCE_FIELDS
            assert source["domain"] in {entry["domain"], "shared"}


def test_scenarios_de_demo_precalcules():
    briefs = {entry["brief"] for entry in PACK["search_cache"]}
    assert {brief for _, brief, _ in export_tech_pack.DEMO_BRIEFS} <= briefs


def test_briefs_du_pack_a_jour():
    cached = {(e["universe"], e["brief"]) for e in PACK["search_cache"]}
    assert cached == {(b["universe"], b["brief"]) for b in export_tech_pack.briefs()}, \
        "Lancer python export_tech_pack.py (version complète)"


def test_produits_cites_presents_dans_le_catalogue():
    for entry in PACK["search_cache"]:
        for source in entry["sources"]:
            product_id = source["metadata"].get("product_id")
            if source["document_type"] == "product" and product_id:
                assert product_id in PACK["catalogue"]


def test_conversation_identique_a_l_agent_precompile():
    fresh = precompile_agent.build()
    for key in ("root", "entries", "nodes", "translations", "brief_cues"):
        assert PACK["conversation"][key] == json.loads(json.dumps(fresh[key])), \
            "Lancer python export_tech_pack.py (version complète)"


def test_catalogue_enrichi():
    assert len(PACK["catalogue"]) == 30
    sheet = PACK["catalogue"]["PR-001"]
    assert sheet["reference"] == "FLV-201" and sheet["heat_stable"] and sheet["ph_min"] == 3.0
    assert PACK["catalogue"]["PR-014"]["is_complement"]
    assert sheet["radar"] == {"warmth": 50, "sweetness": 100, "intensity": 50, "naturalness": 50}
    assert sheet["translations"]["en"]["profile"] == "ripe mango, passion fruit, tropical note"
    assert PACK["conversation"]["languages"] == ["fr", "en", "de"]


def _first_product(entry):
    return next(s["metadata"]["product_id"] for s in entry["sources"]
                if s["document_type"] == "product" and s["metadata"].get("product_id"))


def test_repli_retrouve_le_bon_resultat_pour_un_brief_reformule():
    # Briefs écrits autrement que ceux du cache : le repli doit retrouver la bonne fiche en tête.
    cases = [
        ("arôme vanille caramel pour une boisson protéinée sans sucre", "dairy_aroma", "PR-007"),
        ("Je voudrais un parfum pour bougie sans allergènes", "fragrance", "PR-018"),
        ("shake protéiné saveur mangue passion, moins sucré", "dairy_aroma", "PR-001"),
        ("arôme fraise pour yaourt", "dairy_aroma", "PR-004"),
        ("parfum coco pour crème solaire", "fragrance", "PR-028"),
        ("un arôme pour des chips au barbecue", "dairy_aroma", "PR-016"),
        ("arôme chocolat pour biscuit", "dairy_aroma", "PR-006"),
        ("parfum floral pour savon", "fragrance", "PR-017"),
        ("un arôme menthe pour chewing-gum", "dairy_aroma", "PR-010"),
        ("parfum lavande pour nettoyant écologique", "fragrance", "PR-023"),
        ("arôme cerise pour soda", "dairy_aroma", "PR-013"),
        ("A ripe strawberry flavour for my yogurt", "dairy_aroma", "PR-004"),
        ("A vanilla caramel flavour for a protein drink with no added sugar", "dairy_aroma", "PR-007"),
        ("Ein Duft mit Kokosnuss für Sonnencreme", "fragrance", "PR-028"),
        ("Ein Aroma mit Pfefferminze für Kaugummi", "dairy_aroma", "PR-010"),
    ]
    for brief, domain, expected in cases:
        entry = export_tech_pack.lookup(PACK, brief, domain)
        assert entry is not None, brief
        assert _first_product(entry) == expected, (brief, entry["brief"])


def test_fraise_n_est_pas_frais():
    assert "fraise" in export_tech_pack.keywords("arôme fraise") and "frai" not in export_tech_pack.keywords("arôme fraise")
    assert export_tech_pack.keywords("des bougies") == export_tech_pack.keywords("une bougie")


def test_brief_sans_rapport_sans_repli():
    assert export_tech_pack.lookup(PACK, "Quel temps fera-t-il demain à Paris ?", "fragrance") is None


def test_version_et_historique():
    assert PACK["pack_version"] == export_tech_pack.PACK_VERSION == "1.3"
    assert [entry["version"] for entry in PACK["changelog"]] == ["1.0", "1.1", "1.2", "1.3"]
    assert PACK["conversation"]["format_version"] == "1.3"
