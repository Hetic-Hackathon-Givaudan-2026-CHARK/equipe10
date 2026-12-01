"""Catalogue produits et règles de compatibilité, communs au générateur et au pipeline.

Le catalogue est celui de generate_dataset.py (30 produits PR-001 à PR-030, univers
Arôme / Fragrance) : rien n'est dupliqué ni modifié, il est relu et normalisé ici.
"""

from __future__ import annotations

import re
import unicodedata

import pandas as pd

import generate_dataset

UNIVERSE_MAP = {"arome": "flavor", "flavor": "flavor", "fragrance": "fragrance", "parfum": "fragrance"}
UNIVERSES = ("flavor", "fragrance")

# Statuts de l'application (contrat commun), dans l'ordre d'avancement d'un projet.
APP_STATUSES = (
    "draft",
    "brief_validated",
    "sample_preparing",
    "shipped",
    "testing",
    "validated",
    "ordered",
    "expert_requested",
)

CERTIFICATIONS = ("vegan", "halal", "casher", "bio")


def fold(text: object) -> str:
    """Minuscules, sans accents ni espaces superflus (comparaisons robustes)."""
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return ""
    text = unicodedata.normalize("NFKD", str(text).strip().lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text)


def normalize_universe(value: object) -> str | None:
    """Arôme -> flavor, Fragrance -> fragrance ; None si vide ou inconnu."""
    return UNIVERSE_MAP.get(fold(value))


def split_list(value: object) -> list[str]:
    """« a, b ; c » -> ["a", "b", "c"] (séparateurs , et ;), sans éléments vides."""
    return [part.strip() for part in re.split(r"[;,]", str(value or "")) if part.strip()]


def _certifications(text: str) -> frozenset[str]:
    words = set(re.findall(r"[a-z]+", fold(text)))
    return frozenset(c for c in CERTIFICATIONS if c in words)


def load_products() -> pd.DataFrame:
    """Catalogue normalisé : une ligne par produit, index product_id."""
    df = pd.DataFrame(generate_dataset.products)
    df["universe"] = df["domain"].map(normalize_universe)
    df["family"] = df["family"].str.strip()
    df["applications_set"] = df["applications"].map(lambda v: frozenset(fold(a) for a in split_list(v)))
    df["allergens_text"] = df["allergens"].map(lambda v: "" if fold(v) in {"", "aucun"} else fold(v))
    df["certifications_set"] = df["certifications"].map(_certifications)
    df["restricted"] = df["status"].map(lambda v: fold(v).startswith("restreint"))
    return df.set_index("product_id", drop=False)


def reference_index(products: pd.DataFrame) -> dict[str, str]:
    """Identifiant ou référence commerciale (PR-001, FLV-201…) -> product_id."""
    index = {pid.upper(): pid for pid in products["product_id"]}
    index.update({ref.upper(): pid for ref, pid in zip(products["reference"], products["product_id"])})
    return index


def applications_by_universe(products: pd.DataFrame) -> dict[str, frozenset[str]]:
    return {
        universe: frozenset().union(*products.loc[products["universe"] == universe, "applications_set"])
        for universe in UNIVERSES
    }


def failed_checks(
    product: pd.Series,
    universe: str | None,
    application: str | None,
    allergen_exclusions: list[str],
    certifications_required: list[str],
) -> list[str]:
    """Contrôles non respectés par un produit pour un brief, dans l'ordre de priorité.

    Ordre (utilisé pour unmet_reason) : application (univers ou usage), allergen,
    certification, status. Liste vide = produit compatible.
    """
    failed = []
    if product["universe"] != universe or fold(application) not in product["applications_set"]:
        failed.append("application")
    if any(fold(a) and fold(a) in product["allergens_text"] for a in allergen_exclusions):
        failed.append("allergen")
    if any(fold(c) not in product["certifications_set"] for c in certifications_required):
        failed.append("certification")
    if product["restricted"]:
        failed.append("status")
    return failed
