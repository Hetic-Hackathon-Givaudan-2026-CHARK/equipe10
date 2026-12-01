"""Couche Data Analytics : reproductibilité, formules des KPI, filtres, contrôles, univers, API."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from analytics import catalog, generate_projects, pipeline

OUTPUT_FILTER_CASES = pipeline.OUTPUT_DIR / "filter_cases.json"


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    """Pipeline complet sur les données générées, exports écrits dans un dossier temporaire."""
    out = tmp_path_factory.mktemp("analytics_output")
    result = pipeline.run_pipeline(output_dir=out)
    return result, out, pipeline.read_fact_csv(out / "projects_fact.csv")


# ---------------------------------------------------------------------------
# Reproductibilité
# ---------------------------------------------------------------------------

def test_deux_generations_donnent_exactement_le_meme_csv(tmp_path):
    first = generate_projects.main(tmp_path / "a")
    second = generate_projects.main(tmp_path / "b")
    for a, b in zip(first, second):
        assert a.read_bytes() == b.read_bytes()


def test_donnees_versionnees_identiques_a_la_generation(tmp_path):
    projects, events = generate_projects.main(tmp_path)
    assert pd.read_csv(projects, dtype=str).equals(pd.read_csv(pipeline.DATA_DIR / "projects_raw.csv", dtype=str))
    assert pd.read_csv(events, dtype=str).equals(pd.read_csv(pipeline.DATA_DIR / "events_raw.csv", dtype=str))


def test_projects_fact_reproductible(tmp_path):
    pipeline.run_pipeline(output_dir=tmp_path / "a")
    pipeline.run_pipeline(output_dir=tmp_path / "b")
    for name in ("projects_fact.csv", "projects_fact.json", "quality_report.json", "filter_cases.json"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_cent_projets_synthetiques_marques(exported):
    _, _, fact = exported
    assert len(fact) == 100 and fact["project_id"].is_unique
    assert (fact["source"] == "synthetic").all() and fact["is_synthetic"].all()
    assert set(fact["client_id"].dropna()) <= {f"CL-{i:03d}" for i in range(1, 11)}
    assert list(fact.columns) == pipeline.CONTRACT_COLUMNS


# ---------------------------------------------------------------------------
# Formules des KPI sur un jeu construit à la main
# ---------------------------------------------------------------------------

def _row(**values) -> dict:
    row = {column: None for column in pipeline.CONTRACT_COLUMNS}
    row.update(source="synthetic", is_synthetic=True, client_id="CL-001", status="testing",
               has_compatible_reference=True, expert_requested=False,
               data_quality_flags=[], excluded_from_kpi=False)
    row.update(values)
    return row


@pytest.fixture()
def hand_fact() -> pd.DataFrame:
    return pd.DataFrame([
        # Compte pour la North Star : confirmé (10 h) avant l'échantillon (12 h), sans expert.
        _row(project_id="T1", universe="flavor", application="yaourt", family_requested="Gourmand",
             created_at="2026-07-01T08:00:00Z", recommendation_confirmed_at="2026-07-01T10:00:00Z",
             sample_requested_at="2026-07-01T12:00:00Z", time_to_sample_hours=4.0,
             sample_feedback_decision="validate", sample_feedback_score=9),
        # Confirmation APRÈS la demande d'échantillon : hors North Star.
        _row(project_id="T2", universe="flavor", application="glace", family_requested="Gourmand",
             created_at="2026-07-02T08:00:00Z", recommendation_confirmed_at="2026-07-02T20:00:00Z",
             sample_requested_at="2026-07-02T18:00:00Z", time_to_sample_hours=10.0,
             sample_feedback_decision="modify", sample_feedback_score=5),
        # Expert demandé : hors North Star.
        _row(project_id="T3", universe="flavor", application="yaourt", family_requested="Fruité",
             created_at="2026-08-01T08:00:00Z", recommendation_confirmed_at="2026-08-01T09:00:00Z",
             sample_requested_at="2026-08-01T14:00:00Z", time_to_sample_hours=6.0, expert_requested=True),
        # Confirmé, pas d'échantillon.
        _row(project_id="T4", universe="fragrance", application="lessive", family_requested="Propre",
             created_at="2026-09-01T08:00:00Z", recommendation_confirmed_at="2026-09-01T09:00:00Z", status="brief_validated"),
        # Sans référence compatible.
        _row(project_id="T5", universe="fragrance", application="lessive", family_requested="Propre",
             created_at="2026-09-02T08:00:00Z", has_compatible_reference=False, unmet_reason="allergen", status="draft"),
        # Exclu (erreur bloquante) : ne doit compter nulle part.
        _row(project_id="T6", universe="fragrance", application="savon", family_requested="Floral",
             created_at="2026-09-03T08:00:00Z", recommendation_confirmed_at="2026-09-03T09:00:00Z",
             sample_requested_at="2026-09-03T10:00:00Z", time_to_sample_hours=2.0,
             sample_feedback_decision="validate", sample_feedback_score=10,
             data_quality_flags=["invalid_date"], excluded_from_kpi=True),
    ], columns=pipeline.CONTRACT_COLUMNS)


def test_formules_kpi_global(hand_fact):
    kpi = pipeline.compute_kpis(hand_fact)["global"]
    assert kpi["projects"] == 5
    assert kpi["north_star"] == 0.2                      # T1 / 5
    assert kpi["proposal_to_sample"] == 0.75             # T1, T2, T3 / 4 compatibles
    assert kpi["median_time_to_sample_hours"] == 6.0     # médiane de 4, 10, 6
    assert kpi["no_compatible_reference_rate"] == 0.2    # T5 / 5
    assert kpi["sample_validation_rate"] == 0.5          # T1 / (T1, T2)
    assert kpi["funnel"] == {"initiated": 5, "compatible_reference": 4, "recommendation_confirmed": 4,
                             "sample_requested": 3, "sample_validated": 1}
    assert kpi["unmet_heatmap"] == {
        "flavor": [], "fragrance": [{"application": "lessive", "family_requested": "Propre", "count": 1}]
    }
    assert kpi["families_requested"] == {
        "flavor": [{"family_requested": "Gourmand", "count": 2}, {"family_requested": "Fruité", "count": 1}],
        "fragrance": [{"family_requested": "Propre", "count": 2}],
    }


def test_formules_kpi_par_univers_et_denominateur_nul(hand_fact):
    fragrance = pipeline.compute_kpis(hand_fact)["by_universe"]["fragrance"]
    assert fragrance["projects"] == 2
    assert fragrance["north_star"] == 0.0
    assert fragrance["proposal_to_sample"] == 0.0        # 0 échantillon / 1 compatible
    assert fragrance["median_time_to_sample_hours"] is None
    assert fragrance["sample_validation_rate"] is None   # aucun avis : null, jamais 0
    empty = pipeline.compute_kpis(hand_fact, {"application": "inexistante"})["global"]
    assert empty["projects"] == 0
    assert all(empty[k] is None for k in ("north_star", "proposal_to_sample", "no_compatible_reference_rate",
                                          "sample_validation_rate", "median_time_to_sample_hours"))


def test_time_to_sample_et_colonnes_calculees():
    live = pipeline.live_to_fact([{
        "project_id": "APP-1", "client_id": "client-réel-42", "created_at": "2026-11-30T10:00:00Z",
        "universe": "Arôme", "application": "Yaourt", "status": "testing", "brief": "Yaourt vanille",
        "has_compatible_reference": True, "recommendation_confirmed_at": "2026-11-30T11:00:00Z",
        "sample_requested_at": "2026-11-30 17:30:00+02:00", "sample_feedback_decision": "validate",
        "sample_feedback_score": 8,
    }]).iloc[0]
    assert live["time_to_sample_hours"] == 5.5           # 15 h 30 UTC − 10 h UTC
    assert live["universe"] == "flavor" and live["application"] == "yaourt"
    assert live["source"] == "app" and not live["is_synthetic"]
    assert live["client_id"].startswith("APP-") and "42" not in live["client_id"]
    assert live["data_quality_flags"] == [] and not live["excluded_from_kpi"]


# ---------------------------------------------------------------------------
# Cohérence des filtres (cas exportés pour l'équipe Tech)
# ---------------------------------------------------------------------------

def _manual_filter(fact: pd.DataFrame, filters: dict) -> pd.DataFrame:
    """Filtrage réécrit indépendamment de pipeline.apply_filters."""
    keep = []
    for _, row in fact.iterrows():
        ok = True
        period = filters.get("period")
        if period:
            day = (row["created_at"] or "")[:10]
            ok &= bool(day) and period["start"] <= day <= period["end"]
        for key, column in (("universe", "universe"), ("application", "application"),
                            ("family", "family_requested"), ("status", "status")):
            if key in filters:
                allowed = filters[key] if isinstance(filters[key], list) else [filters[key]]
                ok &= row[column] in allowed
        keep.append(ok)
    return fact[pd.Series(keep, index=fact.index)]


def _without_filters(kpis: dict) -> dict:
    return {k: v for k, v in kpis.items() if k != "filters"}


def test_au_moins_huit_combinaisons_de_filtres():
    cases = pipeline.FILTER_CASES
    assert len(cases) >= 8
    used = {key for case in cases for key in case["filters"]}
    assert used == {"period", "universe", "application", "family", "status"}
    assert sum(len(case["filters"]) >= 2 for case in cases) >= 3


@pytest.mark.parametrize("case", pipeline.FILTER_CASES, ids=[c["name"] for c in pipeline.FILTER_CASES])
def test_kpi_filtres_identiques_au_calcul_direct(exported, case):
    result, out, fact = exported
    direct = pipeline.compute_kpis(fact, case["filters"])
    recomputed = pipeline.compute_kpis(_manual_filter(fact, case["filters"]))
    assert _without_filters(recomputed) == _without_filters(direct)
    exported_case = next(c for c in json.loads((out / "filter_cases.json").read_text(encoding="utf-8"))["cases"]
                         if c["name"] == case["name"])
    assert exported_case["expected"] == json.loads(json.dumps(direct))


def test_filter_cases_versionnes_a_jour(exported):
    _, out, _ = exported
    fresh = json.loads((out / "filter_cases.json").read_text(encoding="utf-8"))
    committed = json.loads(OUTPUT_FILTER_CASES.read_text(encoding="utf-8"))
    assert committed == fresh, "Relancer : python -m analytics.pipeline"


def test_api_et_csv_donnent_les_memes_kpi(exported):
    result, _, fact = exported
    assert json.loads(json.dumps(pipeline.compute_kpis(fact))) == json.loads(json.dumps(result["kpi"]))


# ---------------------------------------------------------------------------
# Contrôles qualité
# ---------------------------------------------------------------------------

def test_controles_detectent_les_erreurs_injectees(exported):
    result, _, fact = exported
    quality = result["quality"]
    assert quality["duplicates_removed"] == {"projects": 3, "events": 2}
    by_flag = quality["by_flag"]
    assert by_flag["missing_value"] == 10        # 2 dates, 2 univers, 2 applications, 1 client, 3 briefs
    assert by_flag["universe_mismatch"] == 4
    assert by_flag["unknown_reference"] == 3
    assert by_flag["invalid_date"] == 3          # 30 février, 31 septembre, échantillon avant création
    assert by_flag["incompatible_allergen"] > 0 and by_flag["incompatible_certification"] > 0
    assert by_flag["incompatible_application"] > 0

    raw = pd.read_csv(pipeline.DATA_DIR / "projects_raw.csv", dtype=str, keep_default_na=False)
    unknown_ids = raw.loc[raw["proposed_references"].str.contains("PR-099|FLV-299|FRG-199"), "project_id"]
    flagged = fact.set_index("project_id")["data_quality_flags"]
    assert all("unknown_reference" in flagged[pid] for pid in unknown_ids)
    bad_dates = raw.loc[raw["created_at"].isin(["2026-02-30 10:00", "31/09/2026 08:30"]), "project_id"]
    assert all("invalid_date" in flagged[pid] for pid in bad_dates)


def test_lignes_bloquantes_exclues_mais_exportees(exported):
    _, _, fact = exported
    blocking = fact["data_quality_flags"].map(lambda f: bool(set(f) & pipeline.BLOCKING_FLAGS))
    assert fact.loc[blocking, "excluded_from_kpi"].all()
    assert 0 < fact["excluded_from_kpi"].sum() < len(fact)
    # Un brief manquant est signalé sans être bloquant.
    brief_missing = fact[fact["brief"].isna() & ~blocking & fact["created_at"].notna() & fact["universe"].notna()
                         & fact["application"].notna() & fact["client_id"].notna()]
    assert len(brief_missing) == 3
    assert not brief_missing["excluded_from_kpi"].any()
    assert all("missing_value" in f for f in brief_missing["data_quality_flags"])


def test_environ_quinze_pour_cent_sans_reference_compatible(exported):
    _, _, fact = exported
    kept = fact[~fact["excluded_from_kpi"]]
    unmet = kept[~kept["has_compatible_reference"]]
    assert len(unmet) == 15
    assert unmet["unmet_reason"].value_counts().to_dict() == {
        "no_match": 4, "allergen": 3, "certification": 3, "application": 3, "status": 2
    }
    assert kept.loc[kept["has_compatible_reference"], "unmet_reason"].isna().all()


def test_controles_sur_les_projets_de_l_application():
    live = pipeline.live_to_fact([
        {"project_id": "APP-A", "client_id": "c", "created_at": "2026-02-30T10:00:00Z", "universe": "flavor",
         "application": "yaourt", "status": "draft", "brief": "b", "has_compatible_reference": True},
        {"project_id": "APP-B", "client_id": "c", "created_at": "2026-11-02T10:00:00Z", "universe": "Cosmétique",
         "application": "savon", "status": "draft", "brief": "b", "has_compatible_reference": True},
        {"project_id": "APP-C", "client_id": "c", "created_at": "2026-11-02T10:00:00Z", "universe": "fragrance",
         "application": "savon", "status": "testing", "brief": "b", "has_compatible_reference": True,
         "sample_requested_at": "2026-11-01T10:00:00Z"},
    ]).set_index("project_id")
    assert "invalid_date" in live.at["APP-A", "data_quality_flags"]
    assert "universe_mismatch" in live.at["APP-B", "data_quality_flags"]
    assert "invalid_date" in live.at["APP-C", "data_quality_flags"]
    assert live["excluded_from_kpi"].all()


# ---------------------------------------------------------------------------
# Arômes et parfums jamais mélangés
# ---------------------------------------------------------------------------

def test_univers_jamais_melanges(exported):
    result, _, fact = exported
    kept = fact[~fact["excluded_from_kpi"]]
    kpi = result["kpi"]
    assert sum(kpi["by_universe"][u]["projects"] for u in catalog.UNIVERSES) == kpi["global"]["projects"]
    for universe in catalog.UNIVERSES:
        own = kept[kept["universe"] == universe]
        other = next(u for u in catalog.UNIVERSES if u != universe)
        block = kpi["by_universe"][universe]
        assert block["unmet_heatmap"][other] == [] and block["families_requested"][other] == []
        for entry in kpi["global"]["unmet_heatmap"][universe]:
            assert entry["application"] in set(own["application"])
        catalog_families = set(catalog.load_products().query("universe == @universe")["family"])
        for entry in block["families_requested"][universe]:
            assert entry["family_requested"] in set(own["family_requested"].dropna()) | {None}
        assert {e["family_requested"] for e in block["families_requested"][universe]} - {None} <= catalog_families
    # Les projets à l'univers incohérent sont exclus de toutes les agrégations.
    mismatch = fact[fact["data_quality_flags"].map(lambda f: "universe_mismatch" in f)]
    assert len(mismatch) == 4 and mismatch["excluded_from_kpi"].all()


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

def test_analytics_refresh_et_snapshot(client):
    live = {
        "project_id": "APP-DEMO-1", "client_id": "client-reel", "created_at": "2026-11-30T09:00:00Z",
        "universe": "fragrance", "application": "lessive", "family_requested": "Propre", "status": "shipped",
        "brief": "Lessive fraîcheur", "has_compatible_reference": True,
        "recommendation_confirmed_at": "2026-11-30T09:30:00Z", "sample_requested_at": "2026-11-30T12:00:00Z",
        "expert_requested": False,
    }
    response = client.post("/analytics/refresh", json={"live_projects": [live]})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"generated_at", "projects", "kpi", "quality"}
    assert len(body["projects"]) == 101
    app_row = next(p for p in body["projects"] if p["source"] == "app")
    assert app_row["is_synthetic"] is False and app_row["client_id"].startswith("APP-")
    assert app_row["time_to_sample_hours"] == 3.0 and app_row["excluded_from_kpi"] is False
    assert body["quality"]["by_source"] == {"app": 1, "synthetic": 100}
    assert client.get("/analytics/snapshot").json() == body

    # Sans corps : uniquement les 100 projets synthétiques.
    synthetic = client.post("/analytics/refresh").json()
    assert len(synthetic["projects"]) == 100
    assert synthetic["kpi"]["global"]["projects"] == body["kpi"]["global"]["projects"] - 1
