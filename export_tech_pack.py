"""Pack de données pour l'application Tech : les résultats de notre IA, précalculés.

Le jour de la présentation, l'application doit garder notre IA même si le service Data
(ngrok) ne répond pas. Ce script produit un seul fichier JSON, à embarquer dans l'app :

1. `search_cache` : les résultats de notre recherche sémantique (embeddings
   qwen3-embedding:4b + reclassement), exactement au format de POST /search, pour les
   briefs qu'on s'attend à voir : scénarios de démo de l'application, cas de test,
   et un brief par produit fini × profil. Si /search ne répond pas, l'app prend le
   brief en cache le plus proche (mêmes mots) au lieu de perdre notre IA.
2. `conversation` : les questions précises de notre agent de qualification
   (agent_precompile.json), qui remplacent les questions génériques.
3. `catalogue` : le catalogue enrichi pour les contrôles de compatibilité
   (familles de l'app, allergènes réglementaires UE, plages de pH, chaleur, cuisson).

Nécessite la version complète (Ollama + index ChromaDB) : python export_tech_pack.py
Sortie : data/export/chark_data_pack.json (format décrit dans docs/PACK_TECH.md).
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import agent
import app_applications
import config
import precompile_agent

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "data" / "export" / "chark_data_pack.json"
PACK_VERSION = "1.3"
# Historique des versions du pack : l'application note la version qu'elle embarque.
PACK_CHANGELOG = [
    {"version": "1.0", "date": "2026-12-02",
     "changes": "Première livraison : search_cache (194 briefs en français), conversation (questions "
                "précises), catalogue enrichi, référentiels."},
    {"version": "1.1", "date": "2026-12-02",
     "changes": "Trois langues : conversation.translations (en, de), catalogue[...].translations, 362 briefs "
                "précalculés en français, anglais et allemand. Profil sensoriel : catalogue[...].sensory et "
                "catalogue[...].radar (warmth, sweetness, intensity, naturalness, échelle 0/50/100). Question de "
                "sucrosité. Recherche V2.3 (produit fini, profil et ingrédient cités, dans les trois langues). "
                "search_cache non filtré par client : à passer par keepForClient. Texte des sources coupé "
                "à 400 caractères."},
    {"version": "1.2", "date": "2026-12-03",
     "changes": "conversation.brief_cues : règles qui pré-remplissent les réponses du pack à partir du brief "
                "(masquant, procédé, allergènes, certification, naturalité, intensité, marché, profil, "
                "ingrédients), en français, anglais et allemand ; l'application ne repose plus une question "
                "à laquelle le brief répond déjà. Lecture du masquant (« avec un masquant », « arrière-goût ») "
                "et mots descriptifs (« amertume ») exclus des ingrédients."},
    {"version": "1.3", "date": "2026-12-03",
     "changes": "Rapport de tests du 3 décembre : question du masquant avec « Je ne sais pas encore » ; "
                "masquant compris sans le mot (« qui cache le goût de la protéine ») ; un profil lu dans le "
                "brief qui n'existe pas pour le produit fini (« fraîche » pour une lessive) n'élimine plus tout. "
                "search_cache recalculé avec la recherche V2.4 (fiches du catalogue ajoutées aux candidats, "
                "masquant remonté, fiche incompatible avec une contrainte du brief jamais en tête). "
                "brief_cues : un produit cité par sa référence ou son nom (« proche de Pêche Abricot "
                "FLV-208 ») donne son profil, la question du profil n'est plus posée."},
]
TOP_K = 10  # comme l'application (api/src/data.ts : top_k 10)
TEXT_LIMIT = 400
DATA_DOMAINS = {"flavor": "dairy_aroma", "fragrance": "fragrance"}

# Scénarios de démonstration de l'application (README et seed de hackathon-app, relus le
# 2026-12-02) : ce sont les briefs qui seront tapés le jour de la présentation.
DEMO_BRIEFS = [
    ("flavor", "Un arôme vanille-caramel sans sucre ajouté pour ma boisson protéinée, vendue en France", "parcours 1 (Léa)"),
    ("fragrance", "Un parfum d'ambiance pour nos bougies, sans allergène à déclarer", "parcours 2 (Marc)"),
    ("flavor", "Une version allégée en sucre de notre shake mangue-passion, peu acide, sans arrière-goût de protéine.", "projet de démo (Léa)"),
    ("flavor", "Une boisson énergétique aux fruits rouges, goût franc, sans sucre ajouté.", "projet de démo (Léa)"),
    ("flavor", "Une eau vitaminée au citron avec une pointe de gingembre, très rafraîchissante.", "projet de démo (Léa)"),
    ("fragrance", "Une senteur florale premium, propre et légèrement musquée, pour notre gamme de savons artisanaux.", "projet de démo (Marc)"),
    ("fragrance", "Un parfum agrumes lumineux et festif pour un coffret de savons de fin d’année.", "projet de démo (Marc)"),
    ("fragrance", "Un gel douche au parfum boisé élégant, pas trop sec, pour une clientèle mixte.", "projet de démo (Marc)"),
]

STOPWORDS = {
    # français
    "avec", "pour", "sans", "dans", "notre", "votre", "nous", "vous", "une", "des", "les", "est",
    "plus", "tres", "trop", "peu", "pas", "que", "qui", "sur", "aux", "cherche", "veux", "voudrais",
    "avez", "quel", "quelle", "proposez", "produit", "projet", "arome", "parfum", "fragrance",
    # anglais
    "with", "without", "from", "this", "that", "your", "flavour", "flavor", "scent", "looking",
    "need", "want", "product",
    # allemand
    "fur", "mit", "ohne", "eine", "einen", "einem", "einer", "unser", "unsere", "unseren", "mein",
    "meine", "meinen", "aroma", "duft", "produkt",
}


def keywords(text: str) -> list[str]:
    """Mots porteurs de sens, sans accents ni pluriel : clé de rapprochement des briefs.

    Mots entiers, pas des racines : « fraise » et « frais » doivent rester distincts.
    """
    words = re.findall(r"[a-z]{4,}", agent.plain(text))
    return sorted({re.sub(r"(?<=[a-z]{3})[sx]$", "", w) for w in words if w not in STOPWORDS})


def lookup(pack: dict, brief: str, domain: str) -> dict | None:
    """Implémentation de référence du repli côté application : l'entrée du cache la plus
    proche du brief (indice de Jaccard sur les mots-clés), ou None sous le seuil."""
    wanted = set(keywords(brief))
    best, best_score = None, 0.0
    for entry in pack["search_cache"]:
        if entry["domain"] != domain:
            continue
        cached = set(entry["keywords"])
        union = wanted | cached
        score = len(wanted & cached) / len(union) if union else 0.0
        if score > best_score:
            best, best_score = entry, score
    return best if best_score >= pack["keyword_rule"]["min_jaccard"] else None


# Les scénarios de démo traduits : l'application accepte aussi l'anglais et l'allemand.
DEMO_BRIEFS_TRANSLATED = [
    ("flavor", "A vanilla-caramel flavour with no added sugar for my protein drink, sold in France", "parcours 1 (Léa), en"),
    ("flavor", "Ein Vanille-Karamell-Aroma ohne Zuckerzusatz für mein Proteingetränk, verkauft in Frankreich", "parcours 1 (Léa), de"),
    ("fragrance", "A room fragrance for our candles, with no allergen to declare", "parcours 2 (Marc), en"),
    ("fragrance", "Ein Raumduft für unsere Kerzen, ohne deklarationspflichtige Allergene", "parcours 2 (Marc), de"),
]


def translated_briefs() -> list[dict]:
    """Briefs en anglais et en allemand : démo, puis chaque produit pour chacune de ses
    applications, rédigés avec les traductions du catalogue (data/reference/i18n_catalogue.json)."""
    from agent_i18n import catalogue_text, product_text

    items = [{"brief": b, "universe": u, "origin": o} for u, b, o in DEMO_BRIEFS_TRANSLATED]
    words = {"en": {"flavor": "A {x} flavour for {app}", "fragrance": "A {x} fragrance for {app}"},
             "de": {"flavor": "Ein Aroma mit {x} für {app}", "fragrance": "Ein Duft mit {x} für {app}"}}
    for lang in ("en", "de"):
        for product in agent.products().values():
            main = product_text(lang, "profile", product).split(",")[0].strip()
            for application in product["applications_list"]:
                brief = words[lang][product["universe"]].format(
                    x=main, app=catalogue_text(lang, "application", application))
                items.append({"brief": brief, "universe": product["universe"],
                              "origin": f"produit × application, {lang}"})
    return items


def briefs() -> list[dict]:
    """Briefs à précalculer, sans doublon : démo, cas de test, produit fini × profil."""
    items = [{"brief": b, "universe": u, "origin": o} for u, b, o in DEMO_BRIEFS]
    for name in ("reference_cases.json", "unseen_cases.json"):
        cases = json.loads((ROOT / "data" / "eval" / name).read_text(encoding="utf-8"))
        for case in cases:
            if case["category"] != "recommandation":
                continue
            universe = agent.parse_brief(case["question"])["universe"] or (
                "fragrance" if "fragrance" in agent.plain(case["question"]) else "flavor")
            items.append({"brief": case["question"], "universe": universe, "origin": f"cas de test {case['id']}"})
    # Chaque produit pour chacune de ses applications (« Un arôme fraise des bois pour yaourt ») :
    # le client cite souvent un ingrédient et un produit précis.
    for product in agent.products().values():
        word = "Un arôme" if product["universe"] == "flavor" else "Un parfum"
        for application in product["applications_list"]:
            items.append({"brief": f"{word} {product['name'].lower()} pour {application}",
                          "universe": product["universe"], "origin": "produit × application"})
    for universe in agent.UNIVERSE_LABELS:
        word = "Un arôme" if universe == "flavor" else "Un parfum"
        # Chaque profil pour chaque application précise du catalogue (« Un arôme fruité pour yaourt »).
        for product in agent.products().values():
            if product["universe"] != universe or agent.is_complement(product):
                continue
            for application in product["applications_list"]:
                items.append({"brief": f"{word} {product['family'].lower()} pour {application}",
                              "universe": universe, "origin": "profil × application"})
        applications = [label for label, _ in app_applications.APP_FAMILIES[universe]]
        applications += [f"{agent.OTHER}:{a}" for a in agent.other_applications(universe)]
        for application in applications:
            candidates = agent.candidates_for(universe, application)
            label = application.split(":", 1)[1] if ":" in application else application.lower()
            for family in sorted({p["family"] for p in candidates}):
                items.append({"brief": f"{word} {family.lower()} pour {label}", "universe": universe,
                              "origin": "produit fini × profil"})
    items += translated_briefs()
    seen, unique = set(), []
    for item in items:
        key = (item["universe"], agent.plain(item["brief"]))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def search_cache() -> list[dict]:
    import api  # version complète : embeddings Ollama + ChromaDB

    if api.config.LIGHT_MODE:
        raise SystemExit("Le pack doit être calculé avec la version complète (LIGHT_MODE vide).")
    entries = []
    for item in briefs():
        domain = DATA_DOMAINS[item["universe"]]
        sources = api.retrieve(item["brief"], TOP_K, domain)
        entries.append({
            "brief": item["brief"],
            "universe": item["universe"],
            "domain": domain,
            "origin": item["origin"],
            "keywords": keywords(item["brief"]),
            # Texte coupé à TEXT_LIMIT caractères : l'application n'en lit que le début (historique : 220).
            "sources": [{**source.model_dump(), "text": source.text[:TEXT_LIMIT]} for source in sources],
        })
        top = [s.doc_id for s in sources if s.document_type == "product"][:3]
        print(f"[{item['universe']}] {item['brief'][:60]:60} -> {', '.join(top)}")
    return entries


def catalogue() -> dict:
    sheets = precompile_agent.product_sheets()
    for pid, sheet in sheets.items():
        product = agent.products()[pid]
        ph = agent.ph_range(product)
        food = [a["id"] for a in agent.allergen_reference()["alimentaires"]["liste"]
                if agent.contains_food_allergen(product, a["id"])]
        sheet.update({
            "ph_min": ph[0] if ph else None,
            "ph_max": ph[1] if ph else None,
            "heat_stable": agent._heat_ok(product),
            "bake_stable": agent._bake_ok(product),
            "sweetener_compatible": agent._sweetener_ok(product),
            "certification_codes": sorted(agent.certifications(product)),
            "food_allergens_eu": food if product["universe"] == "flavor" else [],
            "fragrance_allergens_eu": ([] if agent.plain(product["allergens"]).startswith("aucun")
                                       else [a.strip() for a in product["allergens"].split(",")])
            if product["universe"] == "fragrance" else [],
            "natural_pct": agent.natural_pct(product),
            "is_complement": agent.is_complement(product),
        })
    return sheets


def main() -> None:
    conversation = precompile_agent.build()
    pack = {
        "pack_version": PACK_VERSION,
        "changelog": PACK_CHANGELOG,
        "generated_on": date.today().isoformat(),
        "producer": "équipe Data (equipe10)",
        "data_notice": "Données synthétiques (catalogue, clients, projets) ; allergènes : réglementation UE réelle.",
        "how_to_use": {
            "search_cache": (
                "Si POST /search ne répond pas : choisir l'entrée de même « domain » dont les « keywords » "
                "recouvrent le mieux ceux du brief (racines de 5 lettres, sans accents) ; au-dessus d'un "
                "recouvrement de 0,3 (indice de Jaccard), utiliser ses « sources » comme la réponse de /search, "
                "sinon garder le classement par mots du brief."
            ),
            "conversation": (
                "Partir de entries[univers].by_application[produit fini], afficher question, why et options "
                "(count = références restantes), suivre option.next jusqu'à un nœud result ou expert."
            ),
            "catalogue": "Fiches enrichies, mêmes identifiants PR-… que le seed : contrôles de compatibilité.",
        },
        "keyword_rule": {
            "normalize": "minuscules, sans accents (NFD puis suppression des diacritiques)",
            "words": "mots entiers de lettres a-z, 4 caractères au moins, sans le « s » ou « x » final du pluriel",
            "stopwords": sorted(STOPWORDS),
            "min_jaccard": 0.3,
        },
        "models": {"embeddings": config.EMBED_MODEL, "rerank": config.RERANK, "top_k": TOP_K},
        "search_cache": search_cache(),
        "conversation": {k: conversation[k] for k in ("format_version", "languages", "root", "entries", "nodes",
                                                       "translations", "brief_cues", "evidence", "settings")},
        "catalogue": catalogue(),
        "references": {
            "applications": json.loads((ROOT / "data" / "reference" / "applications.json").read_text(encoding="utf-8")),
            "allergens_eu": agent.allergen_reference(),
        },
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(pack, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{OUTPUT} : {len(pack['search_cache'])} briefs précalculés, "
          f"{len(pack['conversation']['nodes'])} étapes de conversation, "
          f"{len(pack['catalogue'])} fiches, {OUTPUT.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
