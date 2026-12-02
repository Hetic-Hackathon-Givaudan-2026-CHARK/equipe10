"""Applications de l'application Tech (hackathon-app), rattachées à notre catalogue.

L'interface de l'app propose au client quelques produits finis par univers
(« Boisson protéinée », « Lessive ou entretien »…). Notre catalogue, lui, liste
52 applications précises (« boisson protéinée », « adoucissant »…). Ce module
rattache chaque application du catalogue à la famille de l'app qui la couvre,
avec les mêmes règles que l'app (api/src/compatibility.ts, APPLICATIONS.catalogue,
relu le 2026-12-02), pour que les deux équipes parlent des mêmes produits.

Le résultat est publié :
- dans data/reference/applications.json (généré par generate_dataset.py) ;
- dans les métadonnées des fiches produit renvoyées par /search
  (`application_families`), pour que l'app puisse s'appuyer sur nos données.

Module autonome (aucun import du projet) : generate_dataset.py l'utilise.
"""

from __future__ import annotations

import re
import unicodedata

SOURCE = "hackathon-app api/src/compatibility.ts (APPLICATIONS), relu le 2026-12-02"

# Familles de l'app, dans son ordre, avec la règle qui reconnaît une application
# du catalogue (texte en minuscules, sans accents).
APP_FAMILIES: dict[str, list[tuple[str, re.Pattern]]] = {
    "flavor": [
        ("Boisson protéinée", re.compile(r"protein|\bshake")),
        ("Boisson sans sucre", re.compile(
            r"sans sucre|\bsoda|eau (aromatis|petillant)|boisson (energetique|fonctionnelle)|kombucha")),
        ("Produit laitier", re.compile(r"yaourt|lact|creme dessert|\bglace\b|fromage")),
        ("Biscuit ou confiserie", re.compile(r"biscuit|confiserie|\bbarre|chewing|bonbon")),
    ],
    "fragrance": [
        ("Savon ou gel douche", re.compile(r"savon|gel douche")),
        ("Lessive ou entretien", re.compile(r"lessive|adoucissant|nettoyant|vaisselle|menager")),
        ("Bougie ou parfum d’ambiance", re.compile(r"bougie|parfum d.ambiance|diffuseur")),
        ("Soin du visage", re.compile(r"visage|soins? peaux|lingette")),
    ],
}

# Mots du client qui désignent chaque famille, repris de l'app (APPLICATIONS.client) :
# Data et Tech comprennent un brief de la même façon.
APP_CLIENT_WORDS: dict[str, list[tuple[str, re.Pattern]]] = {
    "flavor": [
        ("Boisson protéinée", re.compile(r"protein|\bshake|sportif")),
        ("Boisson sans sucre", re.compile(
            r"(boisson|soda|eau|limonade)[^.]*(sans sucre|zero)|zero sucre|\bsoda|eau (aromatis|petillant)")),
        ("Produit laitier", re.compile(r"yaourt|skyr|laitier|\blait\b|fromage|dessert lact|creme dessert")),
        ("Biscuit ou confiserie", re.compile(r"biscuit|cookie|confiserie|bonbon|gateau|\bbarres?\b|chewing")),
    ],
    "fragrance": [
        ("Savon ou gel douche", re.compile(r"savon|gel douche|douche|\bbain\b")),
        ("Lessive ou entretien", re.compile(r"lessive|adoucissant|entretien|nettoyant|vaisselle|\blinge\b|menager")),
        ("Bougie ou parfum d’ambiance", re.compile(r"bougie|ambiance|diffuseur|interieur")),
        ("Soin du visage", re.compile(r"visage|serum|creme (de jour|de nuit|hydratante)|peaux? sensibles?")),
    ],
}

UNIVERSE_OF_DOMAIN = {"Arôme": "flavor", "Fragrance": "fragrance"}


def plain(text: str) -> str:
    """Minuscules sans accents, comme normalize() de l'app."""
    text = unicodedata.normalize("NFD", str(text).lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch)).strip()


def split_applications(value: str) -> list[str]:
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def families_of(application: str, universe: str) -> list[str]:
    """Familles de l'app qui couvrent une application du catalogue (souvent une seule)."""
    text = plain(application)
    return [label for label, rule in APP_FAMILIES.get(universe, []) if rule.search(text)]


def product_families(product: dict) -> list[str]:
    """Familles de l'app couvertes par au moins une application du produit."""
    universe = UNIVERSE_OF_DOMAIN.get(product["domain"])
    found: list[str] = []
    for application in split_applications(product["applications"]):
        for label in families_of(application, universe):
            if label not in found:
                found.append(label)
    order = [label for label, _ in APP_FAMILIES.get(universe, [])]
    return sorted(found, key=order.index)


def reference(products: list[dict]) -> dict:
    """Référentiel commun : familles de l'app -> applications et produits du catalogue."""
    result: dict = {
        "source": SOURCE,
        "description": (
            "Chaque famille de produit fini proposée par l'application, avec les applications "
            "du catalogue Data qu'elle couvre et les produits correspondants. "
            "« sans_famille » liste les applications du catalogue qu'aucune famille de l'app ne couvre."
        ),
        "universes": {},
    }
    for universe, families in APP_FAMILIES.items():
        applications: dict[str, list[str]] = {}
        for product in products:
            if UNIVERSE_OF_DOMAIN[product["domain"]] != universe:
                continue
            for application in split_applications(product["applications"]):
                applications.setdefault(application, [])
                if product["product_id"] not in applications[application]:
                    applications[application].append(product["product_id"])
        entries = []
        for label, _ in families:
            covered = sorted(a for a in applications if label in families_of(a, universe))
            entries.append({
                "label": label,
                "catalogue_applications": covered,
                "product_ids": sorted({pid for a in covered for pid in applications[a]}),
            })
        orphans = sorted(a for a in applications if not families_of(a, universe))
        result["universes"][universe] = {
            "families": entries,
            "sans_famille": [
                {"application": a, "product_ids": sorted(applications[a])} for a in orphans
            ],
        }
    return result
