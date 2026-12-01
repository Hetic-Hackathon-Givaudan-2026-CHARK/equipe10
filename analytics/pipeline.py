"""Pipeline Data Analytics du tableau de bord « CHARK Intelligence ».

Usage :
    python -m analytics.pipeline

Étapes (fonctions pures, testées dans tests/test_analytics.py) :
    nettoyer  -> clean_projects, clean_events
    joindre   -> join  (projets × produits × événements)
    contrôler -> check (data_quality_flags, excluded_from_kpi) et quality_report
    calculer  -> to_fact (colonnes du contrat commun, ligne par ligne)
    agréger   -> compute_kpis (global + par univers, avec filtres)
    exporter  -> export (projects_fact.csv / .json, kpi_summary.json, quality_report.json,
                 filter_cases.json)

run_pipeline(live_projects) fusionne les 100 projets SYNTHÉTIQUES avec les projets réels
envoyés par l'application (source = "app", is_synthetic = false), au format du contrat.
Contrat, formules et contrôles : docs/ANALYTICS.md.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from analytics import catalog, generate_projects

ANALYTICS_DIR = Path(__file__).resolve().parent
DATA_DIR = ANALYTICS_DIR / "data"
OUTPUT_DIR = ANALYTICS_DIR / "output"

CONTRACT_COLUMNS = [
    "project_id", "source", "is_synthetic", "client_id", "created_at", "universe",
    "application", "family_requested", "status", "brief", "has_compatible_reference",
    "unmet_reason", "recommendation_confirmed_at", "sample_requested_at", "expert_requested",
    "time_to_sample_hours", "sample_feedback_decision", "sample_feedback_score",
    "data_quality_flags", "excluded_from_kpi",
]

FLAG_TYPES = [
    "missing_value", "unknown_reference", "universe_mismatch", "invalid_date",
    "incompatible_allergen", "incompatible_certification", "incompatible_application",
]
# Erreurs bloquantes : la ligne est exportée mais exclue des KPI. missing_value n'est
# bloquant que sur un champ obligatoire (REQUIRED_FIELDS) ; un brief vide ne l'est pas.
BLOCKING_FLAGS = {"unknown_reference", "universe_mismatch", "invalid_date"}
REQUIRED_FIELDS = ["project_id", "client_id", "created_at", "universe", "application", "status"]
UNMET_REASONS = ("no_match", "allergen", "certification", "application", "status")
FEEDBACK_DECISIONS = {"valide": "validate", "validate": "validate", "a modifier": "modify", "modify": "modify"}

ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


# ----------------------------------------------------------------------------
# Utilitaires
# ----------------------------------------------------------------------------

def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or (
        isinstance(value, str) and not value.strip()
    ) or value is pd.NaT


def _or_none(value: Any) -> Any:
    """NaN / NaT / chaîne vide -> None (valeur nulle du contrat)."""
    return None if _is_missing(value) else value


def clean_text(value: Any) -> str:
    """Espaces normalisés (début, fin, multiples) ; chaîne vide si absent."""
    return "" if _is_missing(value) else " ".join(str(value).split())


def parse_datetime(value: Any) -> tuple[pd.Timestamp | None, str]:
    """Date brute -> (Timestamp UTC, état) avec état « ok », « missing » ou « invalid ».

    Formats acceptés : ISO 8601 (avec Z, décalage horaire ou sans fuseau = UTC) et
    JJ/MM/AAAA HH:MM (UTC). Une date impossible (30 février…) est « invalid ».
    """
    if _is_missing(value):
        return None, "missing"
    if isinstance(value, (pd.Timestamp, datetime)):
        stamp = pd.Timestamp(value)
        return (stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")), "ok"
    text = str(value).strip()
    for fmt in ("ISO8601", "%d/%m/%Y %H:%M"):
        try:
            return pd.to_datetime(text, format=fmt, utc=True), "ok"
        except (ValueError, TypeError):
            continue
    return None, "invalid"


def to_iso(stamp: pd.Timestamp | None) -> str | None:
    return None if stamp is None or pd.isna(stamp) else stamp.strftime(ISO_FORMAT)


def normalize_status(value: Any) -> str | None:
    status = catalog.fold(value).replace(" ", "_")
    return status if status in catalog.APP_STATUSES else None


def normalize_family(value: Any) -> str | None:
    text = clean_text(value)
    return text[:1].upper() + text[1:].lower() if text else None


def pseudonymize(client_id: Any) -> str:
    """Pseudonyme stable d'un client de l'application (aucun identifiant réel exporté)."""
    text = clean_text(client_id)
    if not text:
        return ""
    if text.lower().startswith("app-"):  # déjà pseudonymisé par l'application (HMAC, préfixe app-)
        return text
    return "APP-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:10].upper()


# ----------------------------------------------------------------------------
# 1. Nettoyer
# ----------------------------------------------------------------------------

def load_raw(data_dir: Path = DATA_DIR) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Projets et événements bruts (régénérés en mémoire si les CSV sont absents)."""
    project_path, event_path = data_dir / "projects_raw.csv", data_dir / "events_raw.csv"
    if project_path.exists() and event_path.exists():
        read = {"dtype": str, "keep_default_na": False}
        return pd.read_csv(project_path, **read), pd.read_csv(event_path, **read)
    projects, events = generate_projects.build()
    return (
        pd.DataFrame(projects, columns=generate_projects.PROJECT_COLUMNS).astype(str),
        pd.DataFrame(events, columns=generate_projects.EVENT_COLUMNS).astype(str),
    )


def clean_projects(raw: pd.DataFrame) -> pd.DataFrame:
    """Univers flavor/fragrance, dates ISO UTC, textes et listes normalisés, sans doublon."""
    df = raw.copy()
    for column in df.columns:
        df[column] = df[column].map(clean_text)
    df["universe_raw"] = df["universe"]
    df["universe"] = df["universe"].map(catalog.normalize_universe)
    parsed = df["created_at"].map(parse_datetime)
    df["created_at"] = parsed.map(lambda p: p[0])
    df["created_at_state"] = parsed.map(lambda p: p[1])
    df["application"] = df["application"].str.lower()
    df["family_requested"] = df["family_requested"].map(normalize_family)
    df["status"] = df["status"].map(normalize_status)
    df["allergen_exclusions"] = df["allergen_exclusions"].map(catalog.split_list)
    df["certifications_required"] = df["certifications_required"].map(
        lambda v: [catalog.fold(c) for c in catalog.split_list(v)]
    )
    df["proposed_references"] = df["proposed_references"].map(lambda v: [r.upper() for r in catalog.split_list(v)])
    df["is_synthetic"] = df["is_synthetic"].map(lambda v: catalog.fold(v) == "true")
    return df.drop_duplicates(subset="project_id", keep="first").reset_index(drop=True)


def clean_events(raw: pd.DataFrame) -> pd.DataFrame:
    """Dates ISO UTC, décisions validate/modify, notes numériques, sans doublon."""
    df = raw.copy()
    for column in df.columns:
        df[column] = df[column].map(clean_text)
    df = df.drop_duplicates(subset=[c for c in df.columns if c != "event_id"]).reset_index(drop=True)
    parsed = df["event_at"].map(parse_datetime)
    df["event_at"] = parsed.map(lambda p: p[0])
    df["event_state"] = parsed.map(lambda p: p[1])
    df["decision"] = df["decision"].map(lambda v: FEEDBACK_DECISIONS.get(catalog.fold(v)))
    df["score"] = pd.to_numeric(df["score"], errors="coerce")
    return df


# ----------------------------------------------------------------------------
# 2. Joindre (projets × produits × événements)
# ----------------------------------------------------------------------------

def join(projects: pd.DataFrame, events: pd.DataFrame, products: pd.DataFrame) -> pd.DataFrame:
    """Ajoute à chaque projet ses références résolues, leur compatibilité et ses événements."""
    index = catalog.reference_index(products)

    proposals = projects[["project_id", "universe", "application", "allergen_exclusions",
                          "certifications_required", "proposed_references"]].explode("proposed_references")
    proposals = proposals.dropna(subset=["proposed_references"])
    proposals["product_id"] = proposals["proposed_references"].map(index.get)
    known = proposals.dropna(subset=["product_id"]).merge(
        products[["product_id", "universe"]].reset_index(drop=True).rename(columns={"universe": "product_universe"}),
        on="product_id",
    )
    known["failed"] = [
        catalog.failed_checks(products.loc[row.product_id], row.universe, row.application,
                              row.allergen_exclusions, row.certifications_required)
        for row in known.itertuples()
    ]
    per_project = known.groupby("project_id").agg(
        product_ids=("product_id", list),
        product_universes=("product_universe", list),
        failed_checks=("failed", list),
    )
    unknown = proposals[proposals["product_id"].isna()].groupby("project_id")["proposed_references"].agg(list)

    def first_event(kind: str) -> pd.Series:
        rows = events[(events["event_type"] == kind) & events["event_at"].notna()]
        return rows.sort_values("event_at").groupby("project_id")["event_at"].first()

    feedback = (
        events[events["event_type"] == "sample_feedback"].sort_values("event_at")
        .groupby("project_id")[["decision", "score"]].first()
    )
    event_columns = pd.DataFrame({
        "recommendation_confirmed_at": first_event("recommendation_confirmed"),
        "sample_requested_at": first_event("sample_requested"),
    })
    expert_event = events.loc[events["event_type"] == "expert_requested", "project_id"].unique()
    invalid_event = events.loc[events["event_state"] == "invalid", "project_id"].unique()

    df = (
        projects.merge(per_project, left_on="project_id", right_index=True, how="left")
        .merge(unknown.rename("unknown_references"), left_on="project_id", right_index=True, how="left")
        .merge(event_columns, left_on="project_id", right_index=True, how="left")
        .merge(feedback, left_on="project_id", right_index=True, how="left")
    )
    for column in ("product_ids", "product_universes", "failed_checks", "unknown_references"):
        df[column] = df[column].map(lambda v: v if isinstance(v, list) else [])
    df["expert_event"] = df["project_id"].isin(expert_event)
    df["event_date_invalid"] = df["project_id"].isin(invalid_event)
    return df


# ----------------------------------------------------------------------------
# 3. Contrôler
# ----------------------------------------------------------------------------

def check(df: pd.DataFrame, products: pd.DataFrame) -> pd.DataFrame:
    """Calcule data_quality_flags (liste) et excluded_from_kpi pour chaque projet joint."""
    apps = catalog.applications_by_universe(products)
    flags_column, blocking_column = [], []
    for row in df.itertuples():
        flags: set[str] = set()
        blocking = False
        missing_required = [f for f in REQUIRED_FIELDS if f != "created_at" and _is_missing(getattr(row, f))]
        if row.created_at_state == "missing":
            missing_required.append("created_at")
        if missing_required:
            flags.add("missing_value")
            blocking = True
        if _is_missing(row.brief):
            flags.add("missing_value")
        if row.unknown_references:
            flags.add("unknown_reference")
        if not _is_missing(row.universe):
            other = "fragrance" if row.universe == "flavor" else "flavor"
            app = catalog.fold(row.application)
            wrong_app = app in apps[other] and app not in apps[row.universe]
            if wrong_app or any(u != row.universe for u in row.product_universes):
                flags.add("universe_mismatch")
        elif row.universe_raw:
            flags.add("universe_mismatch")  # univers renseigné mais inconnu
        if row.created_at_state == "invalid" or row.event_date_invalid or _chronology_broken(row):
            flags.add("invalid_date")
        # Les contrôles incompatible_* expliquent un brief sans référence compatible. Une
        # référence voisine inadaptée, proposée à côté d'une référence compatible, n'est
        # pas un défaut de données : elle n'est pas signalée.
        has_compatible = any(not failed for failed in row.failed_checks)
        for failed in [] if has_compatible else row.failed_checks:
            if "allergen" in failed:
                flags.add("incompatible_allergen")
            if "certification" in failed:
                flags.add("incompatible_certification")
            if "application" in failed and not _is_missing(row.universe) and all(
                u == row.universe for u in row.product_universes
            ):
                flags.add("incompatible_application")
        blocking = blocking or bool(flags & BLOCKING_FLAGS)
        flags_column.append([f for f in FLAG_TYPES if f in flags])
        blocking_column.append(blocking)
    out = df.copy()
    out["data_quality_flags"] = flags_column
    out["excluded_from_kpi"] = blocking_column
    return out


def _chronology_broken(row: Any) -> bool:
    """Une confirmation ou une demande d'échantillon antérieure à la création est impossible."""
    created = row.created_at
    if created is None or pd.isna(created):
        return False
    return any(
        stamp is not None and not pd.isna(stamp) and stamp < created
        for stamp in (row.recommendation_confirmed_at, row.sample_requested_at)
    )


def quality_report(fact: pd.DataFrame, duplicates_removed: dict | None = None) -> dict:
    """Nombre de projets par type de contrôle, global et par univers."""
    exploded = fact[["project_id", "universe", "data_quality_flags"]].explode("data_quality_flags").dropna(
        subset=["data_quality_flags"]
    )
    exploded["universe"] = exploded["universe"].fillna("unknown")
    by_universe = exploded.groupby(["data_quality_flags", "universe"]).size()
    return {
        "rows_total": int(len(fact)),
        "rows_excluded_from_kpi": int(fact["excluded_from_kpi"].sum()),
        "rows_in_kpi": int((~fact["excluded_from_kpi"]).sum()),
        "rows_with_flags": int(fact["data_quality_flags"].map(bool).sum()),
        "duplicates_removed": duplicates_removed or {},
        "blocking_flags": sorted(BLOCKING_FLAGS) + ["missing_value (champ obligatoire)"],
        "by_flag": {flag: int((exploded["data_quality_flags"] == flag).sum()) for flag in FLAG_TYPES},
        "by_flag_and_universe": {
            flag: {u: int(by_universe.get((flag, u), 0)) for u in (*catalog.UNIVERSES, "unknown")}
            for flag in FLAG_TYPES
        },
        "by_source": {k: int(v) for k, v in fact["source"].value_counts().sort_index().items()},
    }


# ----------------------------------------------------------------------------
# 4. Calculer les colonnes du contrat (ligne par ligne)
# ----------------------------------------------------------------------------

def _unmet_reason(row: Any) -> str | None:
    if not row.product_ids:
        return "no_match"
    order = ["application", "allergen", "certification", "status"]
    closest = min(row.failed_checks, key=lambda f: (len(f), order.index(f[0]) if f else -1))
    return closest[0] if closest else None


def to_fact(checked: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par projet, colonnes et types du contrat commun Data ↔ Tech."""
    rows = []
    for row in checked.itertuples():
        compatible = any(not failed for failed in row.failed_checks)
        created, sample = row.created_at, row.sample_requested_at
        hours = None
        if created is not None and not pd.isna(created) and not pd.isna(sample):
            hours = round((sample - created).total_seconds() / 3600, 2)
            hours = hours if hours >= 0 else None
        has_sample = not pd.isna(sample)
        decision = row.decision if has_sample and isinstance(row.decision, str) else None
        score = row.score if has_sample and not pd.isna(row.score) else None
        rows.append({
            "project_id": row.project_id,
            "source": row.source or "synthetic",
            "is_synthetic": bool(row.is_synthetic),
            "client_id": _or_none(row.client_id),
            "created_at": to_iso(created),
            "universe": _or_none(row.universe),
            "application": _or_none(row.application),
            "family_requested": _or_none(row.family_requested),
            "status": _or_none(row.status),
            "brief": _or_none(row.brief),
            "has_compatible_reference": compatible,
            "unmet_reason": None if compatible else _unmet_reason(row),
            "recommendation_confirmed_at": to_iso(row.recommendation_confirmed_at),
            "sample_requested_at": to_iso(sample),
            "expert_requested": bool(row.expert_event or row.status == "expert_requested"),
            "time_to_sample_hours": hours,
            "sample_feedback_decision": decision,
            "sample_feedback_score": None if score is None else int(score),
            "data_quality_flags": row.data_quality_flags,
            "excluded_from_kpi": bool(row.excluded_from_kpi),
        })
    return pd.DataFrame(rows, columns=CONTRACT_COLUMNS)


def live_to_fact(live_projects: list[dict]) -> pd.DataFrame:
    """Projets réels de l'application (format du contrat) -> lignes du contrat contrôlées.

    source = "app", is_synthetic = false, client_id pseudonymisé ; mêmes règles de
    nettoyage et de contrôle que les projets synthétiques (dates, univers, statuts,
    champs obligatoires, chronologie). Un project_id envoyé deux fois : la dernière
    version est gardée.
    """
    rows = []
    for item in live_projects:
        created, created_state = parse_datetime(item.get("created_at"))
        confirmed, confirmed_state = parse_datetime(item.get("recommendation_confirmed_at"))
        sample, sample_state = parse_datetime(item.get("sample_requested_at"))
        universe_raw = clean_text(item.get("universe"))
        reason = item.get("unmet_reason")
        decision = FEEDBACK_DECISIONS.get(catalog.fold(item.get("sample_feedback_decision")))
        score = pd.to_numeric(item.get("sample_feedback_score"), errors="coerce")
        compatible = item.get("has_compatible_reference")
        rows.append({
            "project_id": clean_text(item.get("project_id")),
            "source": "app",
            "is_synthetic": False,
            "client_id": pseudonymize(item.get("client_id")),
            "created_at": created,
            "created_at_state": created_state,
            "universe": catalog.normalize_universe(universe_raw),
            "universe_raw": universe_raw,
            "application": clean_text(item.get("application")).lower(),
            "family_requested": normalize_family(item.get("family_requested")),
            "status": normalize_status(item.get("status")),
            "brief": clean_text(item.get("brief")),
            "compatible": bool(compatible) if compatible is not None else False,
            "compatible_missing": compatible is None,
            "unmet_reason": reason if reason in UNMET_REASONS else None,
            "recommendation_confirmed_at": confirmed,
            "sample_requested_at": sample,
            "dates_invalid": "invalid" in (confirmed_state, sample_state),
            "expert_requested": bool(item.get("expert_requested")),
            "decision": decision,
            "score": None if pd.isna(score) or not 0 <= score <= 10 else int(score),
            # Contrôles déjà posés par l'application (ex. legacy_without_events) : conservés.
            "incoming_flags": [str(f) for f in (item.get("data_quality_flags") or [])],
            "incoming_excluded": bool(item.get("excluded_from_kpi")),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=CONTRACT_COLUMNS)
    df = df.drop_duplicates(subset="project_id", keep="last").reset_index(drop=True)

    out = []
    for row in df.itertuples():
        flags: set[str] = set()
        missing = [f for f in REQUIRED_FIELDS if f != "created_at" and _is_missing(getattr(row, f))]
        if row.created_at_state == "missing":
            missing.append("created_at")
        if missing or _is_missing(row.brief) or row.compatible_missing:
            flags.add("missing_value")
        if _is_missing(row.universe) and row.universe_raw:
            flags.add("universe_mismatch")
        if row.created_at_state == "invalid" or row.dates_invalid or _chronology_broken(row):
            flags.add("invalid_date")
        flags |= {f for f in row.incoming_flags if f in FLAG_TYPES}
        has_sample = not _is_missing(row.sample_requested_at) and not pd.isna(row.sample_requested_at)
        hours = None
        if has_sample and not pd.isna(row.created_at):
            hours = round((row.sample_requested_at - row.created_at).total_seconds() / 3600, 2)
            hours = hours if hours >= 0 else None
        out.append({
            "project_id": row.project_id,
            "source": "app",
            "is_synthetic": False,
            "client_id": _or_none(row.client_id),
            "created_at": to_iso(row.created_at),
            "universe": _or_none(row.universe),
            "application": _or_none(row.application),
            "family_requested": _or_none(row.family_requested),
            "status": _or_none(row.status),
            "brief": _or_none(row.brief),
            "has_compatible_reference": bool(row.compatible),
            "unmet_reason": None if row.compatible else (_or_none(row.unmet_reason) or "no_match"),
            "recommendation_confirmed_at": to_iso(row.recommendation_confirmed_at),
            "sample_requested_at": to_iso(row.sample_requested_at),
            "expert_requested": bool(row.expert_requested or row.status == "expert_requested"),
            "time_to_sample_hours": hours,
            "sample_feedback_decision": _or_none(row.decision) if has_sample else None,
            "sample_feedback_score": None if not has_sample or _is_missing(row.score) else int(row.score),
            "data_quality_flags": [f for f in FLAG_TYPES if f in flags]
            + list(dict.fromkeys(f for f in row.incoming_flags if f not in FLAG_TYPES)),
            "excluded_from_kpi": bool(missing) or bool(flags & BLOCKING_FLAGS) or row.incoming_excluded,
        })
    return pd.DataFrame(out, columns=CONTRACT_COLUMNS)


# ----------------------------------------------------------------------------
# 5. Agréger les KPI
# ----------------------------------------------------------------------------

def rate(numerator: int, denominator: int, ndigits: int | None = 4) -> float | None:
    """Taux arrondi à ndigits décimales (None : sans arrondi) ; null (jamais 0) si le
    dénominateur vaut 0."""
    if denominator == 0:
        return None
    value = numerator / denominator
    return value if ndigits is None else round(value, ndigits)


def apply_filters(fact: pd.DataFrame, filters: dict | None = None) -> pd.DataFrame:
    """Filtres du tableau de bord : période (created_at, jours UTC inclus), univers,
    application, famille, statut. Chaque filtre accepte une valeur ou une liste ; une
    valeur null n'applique pas le filtre. Période : {"from", "to"} (contrat de l'app)
    ou {"start", "end"} (alias)."""
    filters = filters or {}
    mask = pd.Series(True, index=fact.index)
    period = filters.get("period") or {}
    start, end = period.get("from") or period.get("start"), period.get("to") or period.get("end")
    if start or end:
        created = pd.to_datetime(fact["created_at"], utc=True, errors="coerce")
        if start:
            mask &= created >= pd.Timestamp(start, tz="UTC")
        if end:
            mask &= created < pd.Timestamp(end, tz="UTC") + timedelta(days=1)
    for key, column in (("universe", "universe"), ("application", "application"),
                        ("family", "family_requested"), ("status", "status")):
        value = filters.get(key)
        if value is not None:
            mask &= fact[column].isin(value if isinstance(value, list) else [value])
    return fact[mask]


def _counts(df: pd.DataFrame, columns: list[str]) -> list[dict]:
    if df.empty:
        return []
    grouped = df.groupby(columns, dropna=False).size().reset_index(name="count")
    grouped = grouped.astype(object).where(grouped.notna(), None)
    records = grouped.to_dict("records")
    return sorted(records, key=lambda r: (-r["count"], *[str(r[c] or "") for c in columns]))


def kpi_block(df: pd.DataFrame, ndigits: int | None = 4) -> dict:
    """KPI du contrat sur des lignes déjà filtrées et non exclues.

    ndigits : arrondi des taux (4) et de la médiane (2) ; None = valeurs exactes, pour
    une comparaison à 10⁻⁶ près avec le recalcul du tableau de bord.
    """
    confirmed = pd.to_datetime(df["recommendation_confirmed_at"], utc=True, errors="coerce")
    sample = pd.to_datetime(df["sample_requested_at"], utc=True, errors="coerce")
    compatible = df["has_compatible_reference"].astype(bool)
    expert = df["expert_requested"].astype(bool)
    with_feedback = df["sample_feedback_decision"].notna()
    validated = df["sample_feedback_decision"] == "validate"
    north_star = confirmed.notna() & sample.notna() & (confirmed <= sample) & ~expert
    hours = pd.to_numeric(df["time_to_sample_hours"], errors="coerce").dropna()

    stage_compatible = compatible
    stage_confirmed = stage_compatible & confirmed.notna()
    stage_sample = stage_confirmed & sample.notna()
    stage_validated = stage_sample & validated

    unmet = df[~compatible]
    median = None if hours.empty else float(hours.median())
    return {
        "projects": int(len(df)),
        "north_star": rate(int(north_star.sum()), len(df), ndigits),
        "proposal_to_sample": rate(int(sample.notna().sum()), int(compatible.sum()), ndigits),
        "median_time_to_sample_hours": median if median is None or ndigits is None else round(median, 2),
        "no_compatible_reference_rate": rate(int((~compatible).sum()), len(df), ndigits),
        "sample_validation_rate": rate(int(validated.sum()), int(with_feedback.sum()), ndigits),
        "funnel": {
            "initiated": int(len(df)),
            "compatible_reference": int(stage_compatible.sum()),
            "recommendation_confirmed": int(stage_confirmed.sum()),
            "sample_requested": int(stage_sample.sum()),
            "sample_validated": int(stage_validated.sum()),
        },
        "unmet_heatmap": {
            u: _counts(unmet[unmet["universe"] == u], ["application", "family_requested"])
            for u in catalog.UNIVERSES
        },
        "families_requested": {
            u: _counts(df[df["universe"] == u], ["family_requested"]) for u in catalog.UNIVERSES
        },
    }


def compute_kpis(fact: pd.DataFrame, filters: dict | None = None) -> dict:
    """KPI globaux et par univers, sur les lignes non exclues, après filtres."""
    df = apply_filters(fact, filters)
    df = df[~df["excluded_from_kpi"].astype(bool)]
    return {
        "filters": filters or {},
        "global": kpi_block(df),
        "by_universe": {u: kpi_block(df[df["universe"] == u]) for u in catalog.UNIVERSES},
    }


CONTRACT_VERSION = "1.0"
CONTRACT_RATES = (
    "north_star", "proposal_to_sample", "median_time_to_sample_hours",
    "no_compatible_reference_rate", "sample_validation_rate",
)
FUNNEL_STAGES = ("initiated", "compatible_reference", "recommendation_confirmed", "sample_requested", "sample_validated")


def contract_kpis(fact: pd.DataFrame, filters: dict | None = None) -> dict:
    """KPI globaux au format d'échange de l'application (« kpis ») : mêmes formules et
    mêmes valeurs que compute_kpis(...)["global"], à plat et sans arrondi."""
    df = apply_filters(fact, filters)
    block = kpi_block(df[~df["excluded_from_kpi"].astype(bool)], ndigits=None)
    return {
        **{key: block[key] for key in CONTRACT_RATES},
        "funnel": [{"stage": stage, "count": block["funnel"][stage]} for stage in FUNNEL_STAGES],
        "unmet_heatmap": [
            {"universe": u, **entry} for u in catalog.UNIVERSES for entry in block["unmet_heatmap"][u]
        ],
        "families_requested": [
            {"universe": u, **entry} for u in catalog.UNIVERSES for entry in block["families_requested"][u]
        ],
    }


def _case(name: str, period: tuple[str, str] | None = None, universe: str | None = None,
          application: str | None = None, family: str | None = None, status: str | None = None) -> dict:
    """Cas au format de filter_cases.json : tous les filtres présents, null si absents."""
    return {"name": name, "filters": {
        "period": {"from": period[0], "to": period[1]} if period else None,
        "universe": universe, "application": application, "family": family, "status": status,
    }}


# Combinaisons de filtres exportées pour les tests du tableau de bord (équipe Tech).
FILTER_CASES = [
    _case("aucun filtre"),
    _case("période : été 2026", period=("2026-06-01", "2026-08-31")),
    _case("univers : arômes", universe="flavor"),
    _case("univers : fragrances", universe="fragrance"),
    _case("application : yaourt", application="yaourt"),
    _case("famille : Gourmand", family="Gourmand"),
    _case("statut : validated", status="validated"),
    _case("statut : ordered", status="ordered"),
    _case("fragrances + automne", period=("2026-09-01", "2026-11-30"), universe="fragrance"),
    _case("arômes + Fruité + octobre-novembre", period=("2026-10-01", "2026-11-30"), universe="flavor", family="Fruité"),
    _case("statut expert_requested + fragrance", universe="fragrance", status="expert_requested"),
    _case("filtre sans résultat (taux null)", application="application inexistante"),
]


def build_filter_cases(fact: pd.DataFrame) -> dict:
    """filter_cases.json au format du contrat : lignes utilisées + KPI attendus (exacts)."""
    return {
        "contract_version": CONTRACT_VERSION,
        "description": "Données SYNTHÉTIQUES. KPI attendus (sans arrondi, à comparer à 1e-6 près) "
                       "pour chaque combinaison de filtres appliquée à rows. Voir docs/ANALYTICS.md.",
        "rows": fact_records(fact),
        "cases": [
            {**case, "expected": {k: contract_kpis(fact, case["filters"])[k] for k in CONTRACT_RATES}}
            for case in FILTER_CASES
        ],
    }


# ----------------------------------------------------------------------------
# 6. Exporter
# ----------------------------------------------------------------------------

def _json_value(value: Any) -> Any:
    if isinstance(value, float) and math.isnan(value):
        return None
    if hasattr(value, "item"):  # types numpy
        return value.item()
    return value


def fact_records(fact: pd.DataFrame) -> list[dict]:
    records = [{k: _json_value(v) for k, v in row.items()} for row in fact.to_dict("records")]
    for record in records:  # note sur 10 : entier (la fusion avec l'application la passe en float)
        if record["sample_feedback_score"] is not None:
            record["sample_feedback_score"] = int(record["sample_feedback_score"])
    return records


def write_fact_csv(fact: pd.DataFrame, path: Path) -> None:
    out = fact.copy()
    out["data_quality_flags"] = out["data_quality_flags"].map(lambda f: json.dumps(f))
    for column in ("is_synthetic", "has_compatible_reference", "expert_requested", "excluded_from_kpi"):
        out[column] = out[column].map(lambda v: "true" if v else "false")
    out["sample_feedback_score"] = out["sample_feedback_score"].astype("Int64")
    out.to_csv(path, index=False, lineterminator="\n")


def read_fact_csv(path: Path) -> pd.DataFrame:
    """Relit projects_fact.csv avec les types du contrat (pour les tests et le tableau de bord)."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df = df.replace({"": None})
    for column in ("is_synthetic", "has_compatible_reference", "expert_requested", "excluded_from_kpi"):
        df[column] = df[column] == "true"
    df["data_quality_flags"] = df["data_quality_flags"].map(json.loads)
    df["time_to_sample_hours"] = pd.to_numeric(df["time_to_sample_hours"])
    df["sample_feedback_score"] = pd.to_numeric(df["sample_feedback_score"])
    return df


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def export(result: dict, fact: pd.DataFrame, output_dir: Path = OUTPUT_DIR) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "csv": output_dir / "projects_fact.csv",
        "json": output_dir / "projects_fact.json",
        "kpi": output_dir / "kpi_summary.json",
        "quality": output_dir / "quality_report.json",
        "filters": output_dir / "filter_cases.json",
    }
    write_fact_csv(fact, paths["csv"])
    _write_json(paths["json"], result["projects"])
    _write_json(paths["kpi"], {
        "generated_at": result["generated_at"], "synthetic_data": True,
        "contract_version": result["contract_version"], "kpis": result["kpis"], **result["kpi"],
    })
    _write_json(paths["quality"], result["quality"])
    _write_json(paths["filters"], build_filter_cases(fact))
    return list(paths.values())


# ----------------------------------------------------------------------------
# Point d'entrée
# ----------------------------------------------------------------------------

def build_synthetic_fact(data_dir: Path = DATA_DIR) -> tuple[pd.DataFrame, dict]:
    """Nettoyer -> joindre -> contrôler -> calculer, pour les projets synthétiques."""
    raw_projects, raw_events = load_raw(data_dir)
    products = catalog.load_products()
    projects = clean_projects(raw_projects)
    events = clean_events(raw_events)
    duplicates = {"projects": len(raw_projects) - len(projects), "events": len(raw_events) - len(events)}
    checked = check(join(projects, events, products), products)
    return to_fact(checked), duplicates


def run_pipeline(
    live_projects: list[dict] | None = None,
    data_dir: Path = DATA_DIR,
    output_dir: Path | None = None,
) -> dict:
    """Projets synthétiques (+ projets de l'application) -> résultat du tableau de bord.

    Format d'échange de l'application : contract_version, generated_at, projects_fact,
    kpis. Alias conservés (format de la première version) : projects (= projects_fact),
    kpi (global + par univers, arrondis) et quality.
    Si output_dir est donné, écrit aussi les exports (CSV / JSON) dans ce dossier.
    """
    fact, duplicates = build_synthetic_fact(data_dir)
    if live_projects:
        live = live_to_fact(live_projects)
        fact = pd.concat([fact, live[~live["project_id"].isin(fact["project_id"])]], ignore_index=True)
    records = fact_records(fact)
    result = {
        "contract_version": CONTRACT_VERSION,
        "generated_at": datetime.now(timezone.utc).strftime(ISO_FORMAT),
        "projects_fact": records,
        "kpis": contract_kpis(fact),
        "projects": records,
        "kpi": compute_kpis(fact),
        "quality": quality_report(fact, duplicates),
    }
    if output_dir is not None:
        export(result, fact, output_dir)
    return result


def main() -> None:
    result = run_pipeline(output_dir=OUTPUT_DIR)
    kpi = result["kpi"]["global"]
    print(f"Projets : {len(result['projects'])} (SYNTHÉTIQUES), dont {kpi['projects']} dans les KPI")
    for key in ("north_star", "proposal_to_sample", "median_time_to_sample_hours",
                "no_compatible_reference_rate", "sample_validation_rate"):
        print(f"  {key} : {kpi[key]}")
    print(f"  funnel : {kpi['funnel']}")
    print(f"Contrôles : {result['quality']['by_flag']}")
    print(f"Exports : {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
