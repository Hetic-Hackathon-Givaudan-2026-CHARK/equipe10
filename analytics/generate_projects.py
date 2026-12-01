"""Génère 100 projets synthétiques et leurs événements, de façon reproductible.

Usage :
    python -m analytics.generate_projects

Sorties (données brutes, volontairement imparfaites pour exercer les contrôles) :
    analytics/data/projects_raw.csv   une ligne par projet (+ 3 doublons)
    analytics/data/events_raw.csv     confirmations, demandes d'échantillon, avis, demandes d'expert

Toutes les lignes sont SYNTHÉTIQUES (source = synthetic, is_synthetic = true).
Catalogue (PR-001…PR-030) et clients (CL-001…CL-010) : ceux de generate_dataset.py.
Graine fixe : deux exécutions produisent exactement les mêmes fichiers.

Ce qui est injecté volontairement :
- environ 15 % de briefs sans référence compatible (aucune proposition, allergène,
  certification, application non couverte, produit restreint) ;
- des demandes d'expert (statut expert_requested ou événement en cours de projet) ;
- des valeurs manquantes (famille, brief, date, univers, application, client) ;
- des erreurs : univers incohérent, référence inconnue, date impossible ;
- des formats hétérogènes (dates, univers, séparateurs, espaces) et des doublons.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

import generate_dataset
from analytics import catalog

SEED = 42
N_PROJECTS = 100
DATA_DIR = Path(__file__).resolve().parent / "data"

START = datetime(2026, 6, 1, tzinfo=timezone.utc)
SPAN_MINUTES = 175 * 24 * 60  # créations du 1er juin au 22 novembre 2026 (6 mois)

PROJECT_COLUMNS = [
    "project_id", "source", "is_synthetic", "client_id", "created_at", "universe",
    "application", "family_requested", "allergen_exclusions", "certifications_required",
    "status", "brief", "proposed_references",
]
EVENT_COLUMNS = ["event_id", "project_id", "event_type", "event_at", "decision", "score"]

# Statuts des projets avec une référence compatible (poids de tirage).
STATUS_WEIGHTS = {
    "draft": 6, "brief_validated": 12, "sample_preparing": 12, "shipped": 10,
    "testing": 14, "validated": 14, "ordered": 10, "expert_requested": 7,
}
STAGE = {status: rank for rank, status in enumerate(catalog.APP_STATUSES)}

# Briefs sans référence compatible : nombre de projets par raison (15 au total).
UNMET_PLAN = ["no_match"] * 4 + ["allergen"] * 3 + ["certification"] * 3 + ["application"] * 3 + ["status"] * 2

EXOTIC_APPLICATIONS = {
    "flavor": ["bière sans alcool", "sirop pour la toux", "pâtée pour animaux"],
    "fragrance": ["litière pour chat", "encens", "cire pour voiture"],
}
ALLERGEN_POOL = ["lait", "fruits à coque", "gluten", "limonène", "citral", "coumarine", "linalol", "géraniol"]
RAW_UNIVERSE = {
    "flavor": ["Arôme", "Arôme", "arôme", " Arôme ", "AROME"],
    "fragrance": ["Fragrance", "Fragrance", "fragrance", "FRAGRANCE "],
}


def _fmt_date(rng: random.Random, moment: datetime) -> str:
    """Date brute dans un des trois formats rencontrés dans les exports."""
    kind = rng.choices(["iso", "offset", "fr"], weights=[6, 2, 2])[0]
    if kind == "iso":
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if kind == "offset":
        return (moment + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S") + "+02:00"
    return moment.strftime("%d/%m/%Y %H:%M")


def _hours(rng: random.Random, low: float, high: float) -> timedelta:
    return timedelta(minutes=rng.randint(int(low * 60), int(high * 60)))


def _brief(application: str, family: str | None, exclusions: list[str], certifications: list[str]) -> str:
    text = f"{application[:1].upper()}{application[1:]} au profil {family.lower() if family else 'à définir'}"
    if exclusions:
        text += ", sans " + " ni ".join(exclusions)
    if certifications:
        text += ", certifié " + " et ".join(certifications)
    return text + "."


def build(seed: int = SEED) -> tuple[list[dict], list[dict]]:
    """Construit (projets, événements) bruts. Fonction pure : même graine, même sortie."""
    rng = random.Random(seed)
    products = catalog.load_products()
    clients = [c["client_id"] for c in generate_dataset.clients]
    ids = list(products.index)
    by_universe = {u: [p for p in ids if products.at[p, "universe"] == u] for u in catalog.UNIVERSES}
    families = {u: sorted(set(products.loc[by_universe[u], "family"])) for u in catalog.UNIVERSES}

    unmet_indices = rng.sample(range(N_PROJECTS), len(UNMET_PLAN))
    unmet_reason = dict(zip(unmet_indices, UNMET_PLAN))

    projects: list[dict] = []
    events: list[dict] = []

    def add_event(pid: str, kind: str, moment: datetime, decision: str = "", score: str = "") -> None:
        events.append({
            "event_id": f"EV-{len(events) + 1:04d}", "project_id": pid, "event_type": kind,
            "event_at": _fmt_date(rng, moment), "decision": decision, "score": score,
        })

    for i in range(N_PROJECTS):
        pid = f"SYN-{i + 1:03d}"
        created = START + timedelta(minutes=rng.randrange(SPAN_MINUTES))
        exclusions: list[str] = []
        certifications: list[str] = []
        reason = unmet_reason.get(i)

        if reason is None:
            product = rng.choice([p for p in ids if not products.at[p, "restricted"]])
            row = products.loc[product]
            universe = row["universe"]
            application = rng.choice(catalog.split_list(row["applications"]))
            draw = rng.random()
            family = row["family"] if draw < 0.75 else (None if draw < 0.85 else rng.choice(families[universe]))
            if rng.random() < 0.25:
                exclusions = [rng.choice([a for a in ALLERGEN_POOL if catalog.fold(a) not in row["allergens_text"]])]
            if row["certifications_set"] and rng.random() < 0.35:
                certifications = [rng.choice(sorted(row["certifications_set"]))]
            others = [p for p in by_universe[universe] if p != product]
            proposals = [product] + rng.sample(others, rng.choice([0, 1, 2]))
            rng.shuffle(proposals)
            status = rng.choices(list(STATUS_WEIGHTS), weights=list(STATUS_WEIGHTS.values()))[0]
        else:
            if reason == "no_match":
                universe = rng.choice(catalog.UNIVERSES)
                application = rng.choice(EXOTIC_APPLICATIONS[universe])
                family = rng.choice(families[universe])
                proposals = []
            else:
                if reason == "allergen":
                    product = rng.choice([p for p in ids if products.at[p, "allergens_text"] and not products.at[p, "restricted"]])
                    allergen = catalog.split_list(products.at[product, "allergens"])[0].split("(")[0].strip()
                    exclusions = [allergen]
                elif reason == "certification":
                    product = rng.choice([p for p in ids if not products.at[p, "restricted"] and "casher" not in products.at[p, "certifications_set"]])
                    certifications = ["casher"]
                elif reason == "status":
                    product = rng.choice([p for p in ids if products.at[p, "restricted"]])
                else:  # application non couverte par la référence proposée
                    product = rng.choice([p for p in ids if not products.at[p, "restricted"]])
                row = products.loc[product]
                universe = row["universe"]
                if reason == "application":
                    covered = row["applications_set"]
                    pool = sorted({a for p in by_universe[universe] for a in catalog.split_list(products.at[p, "applications"])
                                   if catalog.fold(a) not in covered})
                    application = rng.choice(pool)
                else:
                    application = rng.choice(catalog.split_list(row["applications"]))
                family = row["family"]
                proposals = [product]
            status = rng.choices(["draft", "brief_validated", "expert_requested"], weights=[35, 25, 40])[0]

        references = [
            p if rng.random() < 0.6 else products.at[p, "reference"] for p in proposals
        ]
        projects.append({
            "project_id": pid,
            "source": "synthetic",
            "is_synthetic": "true",
            "client_id": rng.choice(clients),
            "created_at": _fmt_date(rng, created),
            "universe": rng.choice(RAW_UNIVERSE[universe]),
            "application": application if rng.random() < 0.85 else f"  {application.capitalize()} ",
            "family_requested": family or "",
            "allergen_exclusions": "; ".join(exclusions),
            "certifications_required": "; ".join(certifications),
            "status": status if rng.random() < 0.9 else f" {status.replace('_', ' ').title().replace(' ', '_')}",
            "brief": _brief(application, family, exclusions, certifications).replace(" au ", "  au ", 1 if rng.random() < 0.2 else 0),
            "proposed_references": rng.choice(["; ", ", ", ";"]).join(references),
        })

        # Événements cohérents avec le statut.
        stage = rng.choice([1, 2, 4]) if status == "expert_requested" else STAGE[status]
        if reason is not None:
            stage = 0
        confirmed = sample = None
        if stage >= 1 and rng.random() < 0.9:
            confirmed = created + _hours(rng, 0.5, 48)
        if stage >= 2:
            sample = (confirmed or created) + _hours(rng, 1, 120)
            if confirmed is not None and rng.random() < 0.07:
                confirmed = sample + _hours(rng, 1, 24)  # confirmation après la demande d'échantillon
        if confirmed is not None:
            add_event(pid, "recommendation_confirmed", confirmed)
        if sample is not None:
            add_event(pid, "sample_requested", sample)
            if stage >= 5 or (stage == 4 and rng.random() < 0.5):
                validate = stage >= 5 and rng.random() < 0.75
                add_event(
                    pid, "sample_feedback", sample + timedelta(days=rng.randint(10, 20)),
                    "Validé" if validate else "À modifier",
                    str(rng.randint(7, 10) if validate else rng.randint(3, 6)),
                )
        if status == "expert_requested" or rng.random() < 0.1:
            add_event(pid, "expert_requested", created + _hours(rng, 2, 400))

    _inject_errors(rng, projects, events, unmet_indices)
    return projects, events


def _inject_errors(rng: random.Random, projects: list[dict], events: list[dict], unmet: list[int]) -> None:
    """Erreurs et valeurs manquantes volontaires, sur des projets distincts."""
    candidates = [i for i in range(len(projects)) if i not in unmet]
    chosen = rng.sample(candidates, 17)
    mismatch, unknown, bad_date, bad_order = chosen[0:4], chosen[4:7], chosen[7:9], chosen[9]
    missing = {"created_at": chosen[10:12], "universe": chosen[12:14], "application": chosen[14:16], "client_id": chosen[16:17]}

    for i in mismatch:  # univers incohérent avec l'application et les références proposées
        raw = catalog.normalize_universe(projects[i]["universe"])
        projects[i]["universe"] = "Fragrance" if raw == "flavor" else "Arôme"
    for i, ref in zip(unknown, ["PR-099", "FLV-299", "FRG-199"]):
        projects[i]["proposed_references"] = (projects[i]["proposed_references"] + "; " + ref).lstrip("; ")
    for i, raw in zip(bad_date, ["2026-02-30 10:00", "31/09/2026 08:30"]):
        projects[i]["created_at"] = raw
    # Date impossible : demande d'échantillon antérieure à la création du projet.
    created = projects[bad_order]["created_at"]
    events.append({
        "event_id": f"EV-{len(events) + 1:04d}", "project_id": projects[bad_order]["project_id"],
        "event_type": "sample_requested", "event_at": "2026-05-15T09:00:00Z", "decision": "", "score": "",
    })
    assert created  # la création reste valide : seule la chronologie est impossible
    for column, indices in missing.items():
        for i in indices:
            projects[i][column] = ""
    for i in rng.sample(candidates, 3):  # brief manquant (non bloquant)
        projects[i]["brief"] = ""

    # Doublons : deux copies exactes et une copie au format différent (même projet).
    for i in rng.sample(candidates, 3):
        projects.append(dict(projects[i]))
    projects[-1]["universe"] = projects[-1]["universe"].upper() + " "
    for e in rng.sample(range(len(events)), 2):
        events.append(dict(events[e]))


def main(out_dir: Path = DATA_DIR) -> tuple[Path, Path]:
    projects, events = build()
    out_dir.mkdir(parents=True, exist_ok=True)
    project_path, event_path = out_dir / "projects_raw.csv", out_dir / "events_raw.csv"
    pd.DataFrame(projects, columns=PROJECT_COLUMNS).to_csv(project_path, index=False, lineterminator="\n")
    pd.DataFrame(events, columns=EVENT_COLUMNS).to_csv(event_path, index=False, lineterminator="\n")
    print(f"{N_PROJECTS} projets synthétiques ({len(projects)} lignes brutes, doublons compris) -> {project_path}")
    print(f"{len(events)} événements -> {event_path}")
    return project_path, event_path


if __name__ == "__main__":
    main()
