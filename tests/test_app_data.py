"""Données au format attendu par l'application Tech (hackathon-app).

L'app lit nos métadonnées /search (document_type, client_id, product_id, reference)
et propose au client des familles de produits finis (app_applications.py).
"""

import json
from pathlib import Path

import app_applications
import generate_dataset

ROOT = Path(__file__).resolve().parents[1]


def _documents() -> list[dict]:
    lines = (ROOT / "data" / "rag" / "documents.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_echantillons_et_projets_relies_a_une_fiche_produit():
    # L'app relie l'historique d'un client aux références proposées par product_id.
    product_ids = {p["product_id"] for p in generate_dataset.products}
    for document in _documents():
        metadata = document["metadata"]
        if metadata["type"] in {"sample", "project", "order"}:
            assert metadata["product_id"] in product_ids, document["id"]
            assert metadata["client_id"].startswith("CL-"), document["id"]


def test_fiches_produit_avec_le_vocabulaire_de_l_app():
    products = [d["metadata"] for d in _documents() if d["metadata"]["type"] == "product"]
    assert len(products) == 30
    labels = {u: {label for label, _ in families} for u, families in app_applications.APP_FAMILIES.items()}
    for metadata in products:
        assert metadata["universe"] in {"flavor", "fragrance"}
        assert metadata["applications"]
        families = [f for f in metadata["application_families"].split(", ") if f]
        assert set(families) <= labels[metadata["universe"]]


def test_metadonnees_de_types_simples():
    # Chroma et le contrat /search n'acceptent que str, int, float, bool.
    for document in _documents():
        for key, value in document["metadata"].items():
            assert isinstance(value, (str, int, float, bool)), (document["id"], key)


def test_referentiel_des_applications_a_jour():
    committed = json.loads((ROOT / "data" / "reference" / "applications.json").read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(app_applications.reference(generate_dataset.products)))


def test_chaque_application_du_catalogue_est_classee():
    reference = app_applications.reference(generate_dataset.products)
    for universe in ("flavor", "fragrance"):
        catalogue = {
            a for p in generate_dataset.products
            if app_applications.UNIVERSE_OF_DOMAIN[p["domain"]] == universe
            for a in app_applications.split_applications(p["applications"])
        }
        data = reference["universes"][universe]
        covered = {a for f in data["families"] for a in f["catalogue_applications"]}
        orphans = {o["application"] for o in data["sans_famille"]}
        assert covered | orphans == catalogue and not covered & orphans
        assert all(f["product_ids"] for f in data["families"])


def test_memes_regles_que_l_app():
    assert app_applications.families_of("boisson protéinée", "flavor") == ["Boisson protéinée"]
    assert app_applications.families_of("adoucissant", "fragrance") == ["Lessive ou entretien"]
    assert app_applications.families_of("parfum d'ambiance", "fragrance") == ["Bougie ou parfum d’ambiance"]
    assert app_applications.families_of("chips", "flavor") == []
