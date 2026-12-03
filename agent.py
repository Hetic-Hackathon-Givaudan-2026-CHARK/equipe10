"""Agent de qualification du brief (V3) : des questions précises, justifiées par nos données.

Retour de pré-soutenance : « les questions du chatbot sont très génériques » et « risque
d'augmenter la commande d'échantillons de façon pas très qualifiée ». Réponse :

1. Chaque question vient d'une cause réelle de retouche d'échantillon. Dans le dataset,
   9 des 17 échantillons envoyés sont revenus « à modifier », et chaque fois pour une
   raison qu'une question posée avant l'échantillon aurait couverte : profil (trop boisé,
   trop sucré…), procédé (trop acide, arôme affaibli à la cuisson), intensité ou tenue.
   Chaque question affiche ce « pourquoi » (`REWORK_CAUSES`, vérifié par les tests).
2. Les questions dépendent de l'univers et du produit fini : on ne demande pas la
   température de cuisson pour une lessive, ni le pH d'une base pour un biscuit.
3. Chaque option affiche le nombre de références du catalogue qui restent. Une option qui
   n'en laisse aucune mène à un expert, avec la raison (même code que les KPI :
   unmet_reason).
4. L'agent s'arrête dès qu'il peut recommander (3 références au plus, 3 questions au plus).
   Le résultat liste les critères vérifiés, les points d'attention, et dit si le brief est
   assez qualifié pour un échantillon.

Module déterministe, sans LLM : les réponses sont exactes, instantanées et défendables.
`precompile_agent.py` en tire l'arbre complet (data/agent/agent_precompile.json), que
l'application peut parcourir sans aucun appel réseau.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

import app_applications
import generate_dataset
from agent_i18n import APP_WORDING, LANGS, catalogue_text, product_text, quote, t

ROOT = Path(__file__).resolve().parent
ALLERGENS_PATH = ROOT / "data" / "reference" / "allergenes_ue.json"

ANY = "peu_importe"
OTHER = "autre"
MAX_QUESTIONS = 3
MAX_RESULTS = 3

UNIVERSE_LABELS = {"flavor": "arôme", "fragrance": "fragrance"}

# Cause de chaque échantillon revenu « À modifier », rattachée à la question qui l'aurait
# évitée. Un test vérifie que chaque retouche du dataset est classée ici.
REWORK_CAUSES: dict[str, tuple[str, ...]] = {
    "SMP-001": ("procede", "masquant"),  # trop acide + arrière-goût de protéine
    "SMP-002": ("intensite",),           # la mangue manque d'intensité
    "SMP-004": ("profil",),              # trop boisé, manque de rondeur
    "SMP-006": ("intensite",),           # presque plus rien sur le linge sec (tenue)
    "SMP-007": ("profil",),              # note musquée trop dominante
    "SMP-009": ("procede",),             # affaibli après cuisson à 190 °C
    "SMP-011": ("sucrosite",),           # trop sucré, le miel écrase le néroli
    "SMP-014": ("profil",),              # yuzu trop amer
    "SMP-016": ("intensite",),           # parfum trop discret
}

FAQ_SAMPLES = t("fr", "sample_policy")


def plain(text: object) -> str:
    return app_applications.plain(str(text or ""))


# ---------------------------------------------------------------------------
# Catalogue et données
# ---------------------------------------------------------------------------

SENSORY_AXES = ("fraicheur_chaleur", "sucrosite", "acidite", "amertume")


@lru_cache(maxsize=1)
def products() -> dict[str, dict]:
    sensory = {sp["product_id"]: sp for sp in generate_dataset.sensory_profiles}
    result = {}
    for p in generate_dataset.products:
        result[p["product_id"]] = {
            **p,
            "sensory": {axis: sensory[p["product_id"]][axis] for axis in SENSORY_AXES},
            "sensory_note": sensory[p["product_id"]]["justification"],
            "universe": app_applications.UNIVERSE_OF_DOMAIN[p["domain"]],
            "applications_list": app_applications.split_applications(p["applications"]),
            "app_families": app_applications.product_families(p),
        }
    return result


@lru_cache(maxsize=1)
def allergen_reference() -> dict:
    return json.loads(ALLERGENS_PATH.read_text(encoding="utf-8"))


def food_allergen(allergen_id: str) -> dict:
    return next(a for a in allergen_reference()["alimentaires"]["liste"] if a["id"] == allergen_id)


def contains_food_allergen(product: dict, allergen_id: str) -> bool:
    text = plain(product["allergens"])
    return any(re.search(rf"\b{re.escape(plain(s))}", text) for s in food_allergen(allergen_id)["synonymes"])


def ph_range(product: dict) -> tuple[float, float] | None:
    match = re.search(r"ph (\d+(?:,\d+)?) a (\d+(?:,\d+)?)", plain(product["stability"]))
    if not match:
        return None
    low, high = (float(x.replace(",", ".")) for x in match.groups())
    return low, high


def natural_pct(product: dict) -> int | None:
    match = re.search(r"(\d+) %", product["naturalness"])
    return int(match.group(1)) if match else None


def certifications(product: dict) -> set[str]:
    text = plain(product["certifications"])
    found = {c for c in ("vegan", "halal", "casher", "bio") if re.search(rf"\b{c}\b", text)}
    if "ecolabel" in text:
        found.add("ecolabel")
    return found


def markets(product: dict) -> list[str]:
    return [m.strip() for m in product["markets"].split(",") if m.strip()]


def status_code(product: dict) -> str:
    status = plain(product["status"])
    if status.startswith("disponible"):
        return "disponible"
    if status.startswith("restreint"):
        return "restreint"
    return "developpement"


@lru_cache(maxsize=1)
def rework_stats() -> dict:
    """Retouches d'échantillons du dataset, par question qui les aurait évitées."""
    project_universe = {
        pj["project_id"]: app_applications.UNIVERSE_OF_DOMAIN[pj["domain"]] for pj in generate_dataset.projects
    }
    reworked = [s for s in generate_dataset.samples if s["decision"] == "À modifier"]
    sent = [s for s in generate_dataset.samples if s["decision"] != "En attente du retour client"]
    by_key: dict[str, list[tuple[str, str]]] = {}
    ids_by_key: dict[str, list[tuple[str, str]]] = {}
    for sample in reworked:
        for key in REWORK_CAUSES.get(sample["sample_id"], ()):
            universe = project_universe[sample["project_id"]]
            by_key.setdefault(key, []).append((universe, sample["client_feedback"]))
            # Les mêmes retours par identifiant d'échantillon, pour les citer traduits.
            ids_by_key.setdefault(key, []).append((universe, sample["sample_id"]))
    return {"sent": len(sent), "reworked": len(reworked), "by_key": by_key, "ids_by_key": ids_by_key}


def _feedback_text(lang: str, sample_id: str) -> str:
    if lang == "fr":
        return next(s["client_feedback"] for s in generate_dataset.samples if s["sample_id"] == sample_id)
    return catalogue_text(lang, "feedback", sample_id)


def _rework_sentence(key: str, ctx: dict) -> str:
    stats = rework_stats()
    feedback = stats["ids_by_key"].get(key, [])
    if not feedback:
        return ""
    lang = ctx["lang"]
    # Citations de l'univers du client d'abord (un retour sur un arôme pour un arôme).
    ordered = sorted(feedback, key=lambda item: item[0] != ctx["universe"])
    separator = " ; " if lang == "fr" else "; "
    quotes = separator.join(quote(lang, _feedback_text(lang, sid).rstrip(".")) for _, sid in ordered[:2])
    verb = t(lang, "rework_verb_one" if len(feedback) == 1 else "rework_verb_many")
    return t(lang, "rework", n=len(feedback), total=stats["reworked"], verb=verb,
             what=t(lang, f"what_{key}"), quotes=quotes)


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------

@dataclass
class Option:
    value: str
    label: str
    match: Callable[[dict], bool] | None  # None : n'élimine rien (« peu importe »)


@dataclass
class Question:
    key: str
    kind: str  # "preference" (choix parmi l'existant), "requirement" (contrainte), "complement"
    text: Callable[[dict], str]
    why: Callable[[dict], str]
    options: Callable[[list[dict], dict], list[Option]]
    applies: Callable[[dict], bool] = lambda ctx: True


def _app_label(ctx: dict) -> str:
    app = ctx.get("application") or ""
    lang = ctx.get("lang", "fr")
    if app.startswith(f"{OTHER}:"):
        return catalogue_text(lang, "application", app.split(":", 1)[1])
    if app in APP_WORDING:
        return APP_WORDING[app][lang]
    label = catalogue_text(lang, "app_family", app)
    return label if lang == "de" else label.lower().replace("’", "'")


def _profil_options(candidates: list[dict], ctx: dict) -> list[Option]:
    by_family: dict[str, list[str]] = {}
    for p in candidates:
        by_family.setdefault(p["family"], []).append(p["name"])
    lang = ctx["lang"]
    options = [
        Option(family,
               f"{catalogue_text(lang, 'family', family)} ({', '.join(names[:2])}{'…' if len(names) > 2 else ''})",
               lambda p, f=family: p["family"] == f)
        for family, names in sorted(by_family.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]
    return options + [Option(ANY, t(lang, "opt_profil_any"), None)]


def _beverage(ctx: dict) -> bool:
    app = plain(ctx.get("application"))
    return ctx["universe"] == "flavor" and not re.search(r"biscuit|confiserie|sauce|chips|plat", app)


def _baked(ctx: dict) -> bool:
    app = plain(ctx.get("application"))
    return ctx["universe"] == "flavor" and bool(re.search(r"biscuit|confiserie|chips|plat|sauce", app))


def _heat_ok(p: dict) -> bool:
    return bool(re.search(r"pasteuris|uht|chaleur|cuisson|tres stable", plain(p["stability"])))


def _bake_ok(p: dict) -> bool:
    text = plain(p["stability"])
    return bool(re.search(r"cuisson jusqu|friture|tres stable", text)) and "perte d'intensite" not in text


def _acid_ok(p: dict, ph: float = 3.0) -> bool:
    rng = ph_range(p)
    return "tres stable" in plain(p["stability"]) or (rng is not None and rng[0] <= ph)


def _sweetener_ok(p: dict) -> bool:
    return bool(re.search(r"edulcorant|sucralose|stevia", plain(p["stability"])))


def _procede_options(candidates: list[dict], ctx: dict) -> list[Option]:
    lang = ctx["lang"]
    if ctx["universe"] == "fragrance":
        def alkaline(p):
            rng = ph_range(p)
            return "tensioactif" in plain(p["stability"]) or (rng is not None and rng[0] <= 9 <= rng[1])

        def neutral(p):
            rng = ph_range(p)
            return rng is not None and rng[0] <= 5 and rng[1] >= 7

        options = [
            Option("alcalin", t(lang, "opt_alcalin"), alkaline),
            Option("neutre", t(lang, "opt_neutre"), neutral),
            Option("alcool_cire", t(lang, "opt_alcool_cire"),
                   lambda p: bool(re.search(r"eaux de parfum|bougie", plain(p["stability"])))),
        ]
    elif _baked(ctx):
        options = [
            Option("cuisson", t(lang, "opt_cuisson"), _bake_ok),
            Option("chaleur", t(lang, "opt_chaleur_baked"), _heat_ok),
        ]
    elif "laitier" in plain(ctx.get("application")):
        options = [
            Option("chaleur", t(lang, "opt_chaleur"), _heat_ok),
            Option("acide", t(lang, "opt_acide_laitier"), lambda p: _acid_ok(p, 4.0)),
        ]
    elif "protein" in plain(ctx.get("application")):
        options = [
            Option("chaleur", t(lang, "opt_chaleur"), _heat_ok),
            Option("acide", t(lang, "opt_acide_protein"), lambda p: _acid_ok(p, 3.5)),
        ]
    else:
        options = [
            Option("acide", t(lang, "opt_acide"), _acid_ok),
            Option("chaleur", t(lang, "opt_chaleur"), _heat_ok),
            Option("edulcorants", t(lang, "opt_edulcorants"), _sweetener_ok),
        ]
    return options + [Option(ANY, t(lang, "opt_procede_any"), None)]


def _procede_text(ctx: dict) -> str:
    if ctx["universe"] == "fragrance":
        return t(ctx["lang"], "q_procede_fragrance", app=_app_label(ctx))
    if _baked(ctx):
        return t(ctx["lang"], "q_procede_baked", app=_app_label(ctx))
    return t(ctx["lang"], "q_procede_other", app=_app_label(ctx))


def _procede_why(ctx: dict) -> str:
    if ctx["universe"] == "fragrance":
        ranges = [ph_range(p) for p in products().values() if p["universe"] == "fragrance" and ph_range(p)]
        low, high = min(r[0] for r in ranges), max(r[1] for r in ranges)
        return t(ctx["lang"], "why_procede_fragrance", low=f"{low:g}", high=f"{high:g}")
    return (_rework_sentence("procede", ctx) + " " + t(ctx["lang"], "why_procede_flavor_suffix")).strip()


def _allergen_options(candidates: list[dict], ctx: dict) -> list[Option]:
    lang = ctx["lang"]
    if ctx["universe"] == "fragrance":
        return [
            Option("aucun_declare", t(lang, "opt_aucun_declare"),
                   lambda p: plain(p["allergens"]).startswith("aucun")),
            Option(ANY, t(lang, "opt_allergenes_declared_ok"), None),
        ]
    present = [a for a in ("lait", "fruits_a_coque", "gluten")
               if any(contains_food_allergen(p, a) for p in products().values() if p["universe"] == "flavor")]
    return [Option(a, t(lang, f"opt_sans_{a}"), lambda p, a=a: not contains_food_allergen(p, a))
            for a in present] + [Option(ANY, t(lang, "opt_allergenes_any"), None)]


def _allergen_text(ctx: dict) -> str:
    return t(ctx["lang"], "q_allergenes_fragrance" if ctx["universe"] == "fragrance" else "q_allergenes_flavor")


def _allergen_why(ctx: dict) -> str:
    ref = allergen_reference()
    if ctx["universe"] == "fragrance":
        return t(ctx["lang"], "why_allergenes_fragrance", n=len(ref["parfumants"]["liste"]))
    return t(ctx["lang"], "why_allergenes_flavor", n=len(ref["alimentaires"]["liste"]))


def _certification_options(candidates: list[dict], ctx: dict) -> list[Option]:
    lang = ctx["lang"]
    values = ["vegan", "ecolabel"] if ctx["universe"] == "fragrance" else ["vegan", "halal", "casher", "bio"]
    return [Option(v, t(lang, f"opt_{v}"), lambda p, v=v: v in certifications(p)) for v in values] + [
        Option(ANY, t(lang, "opt_certification_any"), None)
    ]


def _certification_why(ctx: dict) -> str:
    projects = generate_dataset.projects
    asked = [pj for pj in projects
             if re.search(r"vegan|halal|casher|bio\b|ecolabel", plain(pj["constraints"]))]
    return t(ctx["lang"], "why_certification", n=len(asked), total=len(projects))


def _market_options(candidates: list[dict], ctx: dict) -> list[Option]:
    countries: dict[str, int] = {}
    for p in candidates:
        for m in markets(p):
            countries[m] = countries.get(m, 0) + 1
    ordered = sorted(countries, key=lambda c: (-countries[c], c))
    lang = ctx["lang"]
    return [Option(c, catalogue_text(lang, "country", c), lambda p, c=c: c in markets(p)) for c in ordered] + [
        Option(ANY, t(lang, "opt_marche_any"), None)
    ]


def _market_why(ctx: dict) -> str:
    restricted = [p for p in products().values() if p["universe"] == ctx["universe"] and status_code(p) == "restreint"]
    lang = ctx["lang"]
    sep = " : " if lang == "fr" else ": "
    note = "".join(f" {p['reference']} {p['name']}{sep}{_status_detail(p, lang)}." for p in restricted)
    return t(lang, "why_marche") + note


def _status_detail(product: dict, lang: str) -> str:
    """Précision du statut (texte entre parenthèses de la fiche), traduite."""
    return product_text(lang, "status", product).split("(", 1)[1].rstrip(")")


def _naturality_options(candidates: list[dict], ctx: dict) -> list[Option]:
    lang = ctx["lang"]
    if ctx["universe"] == "fragrance":
        return [
            Option("50", t(lang, "opt_nat_50"), lambda p: (natural_pct(p) or 0) >= 50),
            Option("25", t(lang, "opt_nat_25"), lambda p: (natural_pct(p) or 0) >= 25),
            Option(ANY, t(lang, "opt_any"), None),
        ]
    return [
        Option("100", t(lang, "opt_nat_100"), lambda p: plain(p["naturalness"]) == "100 % naturel"),
        Option("naturel", t(lang, "opt_nat_naturel"),
               lambda p: plain(p["naturalness"]) in {"naturel", "100 % naturel"}),
        Option(ANY, t(lang, "opt_nat_any_flavor"), None),
    ]


def _naturality_why(ctx: dict) -> str:
    if ctx["universe"] == "fragrance":
        values = sorted(natural_pct(p) for p in products().values() if p["universe"] == "fragrance" and natural_pct(p))
        return t(ctx["lang"], "why_naturalite_fragrance", low=values[0], high=values[-1])
    return t(ctx["lang"], "why_naturalite_flavor")


def _intensity_options(candidates: list[dict], ctx: dict) -> list[Option]:
    lang, universe = ctx["lang"], ctx["universe"]
    present = {p["intensity"] for p in candidates}
    return [Option(level, t(lang, f"int_{universe}_{level}"), lambda p, level=level: p["intensity"] == level)
            for level in ("faible", "moyenne", "forte") if level in present] + [
        Option(ANY, t(lang, "opt_any"), None)
    ]


def _intensity_why(ctx: dict) -> str:
    return (_rework_sentence("intensite", ctx) + " " + t(ctx["lang"], "why_intensite_suffix")).strip()


def sweetness_label(universe: str, level: int | None, lang: str = "fr") -> str:
    return t(lang, f"sweet_{universe}_{level}") if level is not None else "—"


def _sweetness_options(candidates: list[dict], ctx: dict) -> list[Option]:
    present = {p["sensory"]["sucrosite"] for p in candidates if p["sensory"]["sucrosite"] is not None}
    return [Option(str(level), sweetness_label(ctx["universe"], level, ctx["lang"]),
                   lambda p, level=level: p["sensory"]["sucrosite"] == level)
            for level in (0, 50, 100) if level in present] + [Option(ANY, t(ctx["lang"], "opt_any"), None)]


def _sweetness_why(ctx: dict) -> str:
    return (_rework_sentence("sucrosite", ctx) + " " + t(ctx["lang"], "why_sucrosite_suffix")).strip()


def _masking_options(candidates: list[dict], ctx: dict) -> list[Option]:
    return [Option("oui", t(ctx["lang"], "opt_masquant_oui"), None),
            Option("non", t(ctx["lang"], "opt_masquant_non"), None),
            Option(ANY, t(ctx["lang"], "opt_masquant_any"), None)]


QUESTIONS: list[Question] = [
    Question(
        "profil", "preference",
        lambda ctx: t(ctx["lang"], f"q_profil_{ctx['universe']}", app=_app_label(ctx)),
        lambda ctx: (_rework_sentence("profil", ctx) + " " + t(ctx["lang"], "why_profil_suffix")).strip(),
        _profil_options,
    ),
    Question(
        "masquant", "complement",
        lambda ctx: t(ctx["lang"], "q_masquant"),
        lambda ctx: _rework_sentence("masquant", ctx).strip() or t(ctx["lang"], "why_masquant_default"),
        _masking_options,
        applies=lambda ctx: ctx["universe"] == "flavor" and "protein" in plain(ctx.get("application")),
    ),
    Question("procede", "requirement", _procede_text, _procede_why, _procede_options),
    Question("allergenes", "requirement", _allergen_text, _allergen_why, _allergen_options),
    Question(
        "certification", "requirement",
        lambda ctx: t(ctx["lang"], "q_certification"),
        _certification_why, _certification_options,
    ),
    Question(
        "sucrosite", "preference",
        lambda ctx: t(ctx["lang"], f"q_sucrosite_{ctx['universe']}"),
        _sweetness_why, _sweetness_options,
    ),
    Question(
        "intensite", "preference",
        lambda ctx: t(ctx["lang"], f"q_intensite_{ctx['universe']}"),
        _intensity_why, _intensity_options,
    ),
    Question(
        "naturalite", "requirement",
        lambda ctx: t(ctx["lang"], f"q_naturalite_{ctx['universe']}"),
        _naturality_why, _naturality_options,
    ),
    Question(
        "marche", "requirement",
        lambda ctx: t(ctx["lang"], "q_marche"),
        _market_why, _market_options,
    ),
]
QUESTION_BY_KEY = {q.key: q for q in QUESTIONS}

# Code « besoin non couvert » (contrat analytics : unmet_reason) quand une réponse
# élimine toutes les références.
UNMET_REASON = {"allergenes": "allergen", "certification": "certification", "procede": "application",
                "marche": "status", "naturalite": "no_match", "profil": "no_match", "intensite": "no_match",
                "sucrosite": "no_match"}


# ---------------------------------------------------------------------------
# Univers et produit fini
# ---------------------------------------------------------------------------

def application_options(universe: str, lang: str = "fr") -> list[dict]:
    """Familles de produit fini de l'application, puis « autre produit »."""
    families = [label for label, _ in app_applications.APP_FAMILIES[universe]]
    options = [{"value": label, "label": catalogue_text(lang, "app_family", label),
                "count": len(candidates_for(universe, label))} for label in families]
    options.append({"value": OTHER, "label": t(lang, "opt_other"), "count": len(other_applications(universe))})
    return options


def other_applications(universe: str) -> list[str]:
    """Applications du catalogue qu'aucune famille de l'application ne couvre."""
    apps = []
    for p in products().values():
        if p["universe"] != universe:
            continue
        for app in p["applications_list"]:
            if not app_applications.families_of(app, universe) and app not in apps:
                apps.append(app)
    return sorted(apps, key=plain)


def is_complement(product: dict) -> bool:
    """Le masquant (famille « Fonctionnel ») s'ajoute à un arôme : ce n'est pas un goût à choisir."""
    return product["family"] == "Fonctionnel"


def candidates_for(universe: str, application: str) -> list[dict]:
    pool = [p for p in products().values() if p["universe"] == universe and not is_complement(p)]
    if application.startswith(f"{OTHER}:"):
        wanted = plain(application.split(":", 1)[1])
        return [p for p in pool if wanted in {plain(a) for a in p["applications_list"]}]
    return [p for p in pool if application in p["app_families"]]


def _filter(candidates: list[dict], answers: dict[str, str], ctx: dict) -> tuple[list[dict], str | None]:
    """Applique les réponses ; renvoie aussi la question qui a tout éliminé.

    Les options sont cherchées dans tout l'univers, pas seulement parmi les candidats
    restants : une réponse que plus aucune référence ne respecte élimine tout (expert),
    elle n'est jamais ignorée.
    """
    universe_pool = [p for p in products().values() if p["universe"] == ctx["universe"] and not is_complement(p)]
    for key, value in answers.items():
        question = QUESTION_BY_KEY.get(key)
        if question is None or value == ANY:
            continue
        option = next((o for o in question.options(universe_pool, ctx) if o.value == value), None)
        if option is None:
            return [], key
        if option.match is None:
            continue
        kept = [p for p in candidates if option.match(p)]
        if not kept:
            return [], key
        candidates = kept
    return candidates, None


# ---------------------------------------------------------------------------
# Une étape de conversation
# ---------------------------------------------------------------------------

def _question_payload(question: Question, candidates: list[dict], ctx: dict, step: int) -> dict:
    options = []
    for option in question.options(candidates, ctx):
        count = len(candidates) if option.match is None else sum(option.match(p) for p in candidates)
        options.append({"value": option.value, "label": option.label, "count": count,
                        "expert": count == 0})
    return {
        "type": "question",
        "key": question.key,
        "step": step,
        "max_steps": MAX_QUESTIONS,
        "question": question.text(ctx),
        "why": question.why(ctx),
        "options": options,
        "remaining": len(candidates),
    }


def _useful(question: Question, candidates: list[dict], ctx: dict) -> bool:
    if question.kind == "complement":
        return True
    if question.kind == "preference" and len(candidates) <= MAX_RESULTS:
        return False
    counts = [sum(o.match(p) for p in candidates) for o in question.options(candidates, ctx) if o.match]
    if question.kind == "requirement":
        # Une contrainte est utile dès qu'une réponse écarte une référence : le client doit
        # savoir avant l'échantillon si sa contrainte est tenue (sinon : expert).
        return any(c < len(candidates) for c in counts)
    # Une préférence est utile si une réponse garde des références tout en en écartant d'autres.
    return any(0 < c < len(candidates) for c in counts)


def next_question(candidates: list[dict], answers: dict[str, str], ctx: dict) -> Question | None:
    asked = sum(1 for k in answers if k in QUESTION_BY_KEY)
    if asked >= MAX_QUESTIONS or not candidates:
        return None
    for question in QUESTIONS:
        if question.key in answers or not question.applies(ctx):
            continue
        if _useful(question, candidates, ctx):
            return question
    return None


def step(universe: str | None = None, application: str | None = None,
         answers: dict[str, str] | None = None, brief: str = "", lang: str = "fr") -> dict:
    """Prochaine étape : une question, ou le résultat (recommandations ou expert).

    `lang` (fr, en, de) choisit la langue des textes ; les valeurs (`key`, `value`)
    sont les mêmes dans toutes les langues.
    """
    if lang not in LANGS:
        lang = "fr"
    answers = dict(answers or {})
    prefilled: dict[str, str] = {}
    brief_profile = None
    cited = None
    if brief:
        parsed = parse_brief(brief)
        brief_profile = parsed["answers"].get("profil")
        cited = cited_product(brief)
        universe = universe or parsed["universe"]
        application = application or parsed["application"]
        prefilled = {k: v for k, v in parsed["answers"].items() if k not in answers}

    if universe not in UNIVERSE_LABELS:
        return {
            "type": "question", "key": "univers", "step": 0, "max_steps": MAX_QUESTIONS,
            "question": t(lang, "q_univers"),
            "why": t(lang, "why_univers"),
            "options": [
                {"value": "flavor", "label": t(lang, "opt_flavor"),
                 "count": len([p for p in products().values() if p["universe"] == "flavor"]), "expert": False},
                {"value": "fragrance", "label": t(lang, "opt_fragrance"),
                 "count": len([p for p in products().values() if p["universe"] == "fragrance"]), "expert": False},
            ],
            "remaining": len(products()),
        }

    if not application:
        return {
            "type": "question", "key": "application", "step": 0, "max_steps": MAX_QUESTIONS,
            "question": t(lang, f"q_application_{universe}"),
            "why": t(lang, "why_application"),
            "options": [{**o, "expert": o["count"] == 0} for o in application_options(universe, lang)],
            "remaining": len([p for p in products().values() if p["universe"] == universe]),
        }

    if application == OTHER:
        apps = other_applications(universe)
        return {
            "type": "question", "key": "application", "step": 0, "max_steps": MAX_QUESTIONS,
            "question": t(lang, "q_other"),
            "why": t(lang, "why_other"),
            "options": [{"value": f"{OTHER}:{a}", "label": catalogue_text(lang, "application", a),
                         "count": len(candidates_for(universe, f"{OTHER}:{a}")), "expert": False} for a in apps],
            "remaining": sum(len(candidates_for(universe, f"{OTHER}:{a}")) for a in apps),
        }

    ctx = {"universe": universe, "application": application, "lang": lang}
    # Une réponse lue dans le brief n'est gardée que si c'est une option de la question
    # pour ce produit ; sinon la question sera posée (pas d'orientation expert à tort).
    pool = [p for p in products().values() if p["universe"] == universe and not is_complement(p)]
    start = candidates_for(universe, application)
    # « frais » sans famille Frais pour ce produit fini : on garde l'intention et on présente
    # d'abord les références à la senteur fraîche (profil sensoriel), même si le client répond
    # ensuite « peu importe » à la question du profil.
    if brief_profile == "Frais" and not any(p["family"] == "Frais" for p in start):
        ctx["prefer_fresh"] = True
    if cited and cited["universe"] == universe:
        ctx["similar_to"] = cited["product_id"]
    for key, value in prefilled.items():
        question = QUESTION_BY_KEY.get(key)
        if not question or not question.applies(ctx):
            continue
        # Une contrainte (allergène, certification…) se vérifie sur tout l'univers : si aucune
        # référence ne la tient, c'est un vrai besoin non couvert (expert). Une préférence
        # (« fraîche », « intense »…) doit exister pour ce produit fini ; sinon on pose la
        # question au lieu de tout éliminer.
        scope = start if question.kind == "preference" else pool
        if value in {o.value for o in question.options(scope, ctx)}:
            answers[key] = value

    candidates, blocking = _filter(start, answers, ctx)
    if not start or blocking:
        return _expert(ctx, start, answers)

    question = next_question(candidates, answers, ctx)
    if question is not None:
        asked = sum(1 for k in answers if k in QUESTION_BY_KEY)
        return _question_payload(question, candidates, ctx, asked + 1)
    return _result(candidates, answers, ctx, len(start))


# ---------------------------------------------------------------------------
# Résultat
# ---------------------------------------------------------------------------

def _answer_label(key: str, value: str, ctx: dict) -> str:
    if key == "profil":
        family = catalogue_text(ctx["lang"], "family", value)
        return t(ctx["lang"], "answer_profil", family=family if ctx["lang"] == "de" else family.lower())
    question = QUESTION_BY_KEY[key]
    pool = [p for p in products().values() if p["universe"] == ctx["universe"]]
    option = next((o for o in question.options(pool, ctx) if o.value == value), None)
    return option.label if option else value


def _checks(product: dict, answers: dict[str, str], ctx: dict) -> list[dict]:
    """Critères du brief vérifiés sur la fiche (tous respectés : sinon le produit serait écarté)."""
    lang = ctx["lang"]
    sep = " : " if lang == "fr" else ": "
    sweetness = sweetness_label(product["universe"], product["sensory"]["sucrosite"], lang)
    details = {
        "profil": f"{product_text(lang, 'family', product)}{sep}{product_text(lang, 'profile', product)}",
        "procede": product_text(lang, "stability", product),
        "allergenes": product_text(lang, "allergens", product),
        "certification": product_text(lang, "certifications", product),
        "intensite": t(lang, "check_intensite", level=product_text(lang, "intensity", product)),
        "sucrosite": t(lang, "check_sucrosite", level=sweetness if lang == "de" else _lower_first(sweetness)),
        "naturalite": product_text(lang, "naturalness", product),
        "marche": t(lang, "check_marche", markets=product_text(lang, "markets", product)),
    }
    checks = [{"criterion": "application", "label": _app_label(ctx),
               "detail": t(lang, "check_application", apps=product_text(lang, "applications", product))}]
    for key, value in answers.items():
        if key in details and value != ANY:
            checks.append({"criterion": key, "label": _answer_label(key, value, ctx), "detail": details[key]})
    return checks


def _warnings(product: dict, ctx: dict) -> list[str]:
    lang = ctx["lang"]
    warnings = []
    code = status_code(product)
    if code == "restreint":
        warnings.append(t(lang, "warn_restricted", detail=_status_detail(product, lang)))
    elif code == "developpement":
        warnings.append(t(lang, "warn_development"))
    allergens = plain(product["allergens"])
    if ctx["universe"] == "fragrance" and not allergens.startswith("aucun"):
        warnings.append(t(lang, "warn_fragrance_allergens", allergens=product_text(lang, "allergens", product)))
    if ctx["universe"] == "flavor" and allergens != "aucun":
        warnings.append(t(lang, "warn_food_allergen", allergens=product_text(lang, "allergens", product)))
    return warnings


def _explanation(product: dict, answers: dict[str, str], ctx: dict) -> str:
    lang = ctx["lang"]
    parts = [t(lang, "expl_head", name=product["name"], reference=product["reference"],
               profile=product_text(lang, "profile", product))]
    kept = [_answer_label(k, v, ctx) if lang == "de" else _lower_first(_answer_label(k, v, ctx))
            for k, v in answers.items()
            if k in QUESTION_BY_KEY and k not in ("profil", "masquant") and v != ANY]
    if kept:
        parts.append(t(lang, "expl_criteria", criteria=", ".join(kept)))
    parts.append(t(lang, "expl_terms", dosage=product_text(lang, "dosage", product), days=product["lead_time_days"],
                   moq=product["moq_kg"], price=product["price_eur_kg"]))
    return " ".join(parts)


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def sensory_distance(a: dict, b: dict) -> int:
    """Écart de profil sensoriel entre deux produits (axes renseignés pour les deux)."""
    return sum(abs(a["sensory"][axis] - b["sensory"][axis]) for axis in SENSORY_AXES
               if a["sensory"][axis] is not None and b["sensory"][axis] is not None)


def _rank(candidates: list[dict], ctx: dict | None = None) -> list[dict]:
    order = {"disponible": 0, "restreint": 1, "developpement": 2}
    fresh_first = bool(ctx and ctx.get("prefer_fresh"))
    reference = products().get(ctx.get("similar_to")) if ctx and ctx.get("similar_to") else None
    return sorted(candidates, key=lambda p: (
        # « Proche de FLV-208 » : le produit cité d'abord, puis les plus proches au goût.
        (p["product_id"] != reference["product_id"], sensory_distance(p, reference)) if reference else (0, 0),
        order[status_code(p)],
        fresh_first and p["sensory"]["fraicheur_chaleur"] != 0,
        p["lead_time_days"], p["moq_kg"], p["product_id"]))


def _covered(key: str, answers: dict[str, str], recommended: list[dict], ctx: dict) -> bool:
    """Une cause de retouche est couverte si le client y a répondu, ou si elle ne fait courir
    aucun risque aux références proposées (toutes conviennent quelle que soit la réponse)."""
    question = QUESTION_BY_KEY[key]
    if key in answers:
        # « Je ne sais pas encore » sur le profil n'est pas une réponse ; « aucune contrainte »
        # de procédé en est une.
        return not (key == "profil" and answers[key] == ANY)
    if not question.applies(ctx):
        return True
    if key == "profil":
        return True  # non demandé : le client choisit parmi 3 cartes au plus, profil affiché
    matches = [o.match for o in question.options(recommended, ctx) if o.match]
    return all(match(p) for match in matches for p in recommended)


def _qualification(answers: dict[str, str], recommended: list[dict], ctx: dict) -> dict:
    """Le brief couvre-t-il les causes de retouche observées ? (critère d'échantillon)"""
    stats = rework_stats()
    covered = {key for key in stats["by_key"] if _covered(key, answers, recommended, ctx)}
    open_risks = [
        {"criterion": key, "reworks": len(feedback)}
        for key, feedback in sorted(stats["by_key"].items(), key=lambda kv: -len(kv[1]))
        if key not in covered
    ]
    # Une retouche est évitée si toutes ses causes sont couvertes (un échantillon compte une fois).
    avoided = sum(1 for causes in REWORK_CAUSES.values() if set(causes) <= covered)
    return {
        "qualified": not any(r["criterion"] in ("profil", "procede") for r in open_risks),
        "covered_criteria": sorted(covered),
        "open_risks": open_risks,
        "message": (t(ctx["lang"], "qualif_covered", n=avoided, total=stats["reworked"])
                    if avoided else t(ctx["lang"], "qualif_none")),
    }


def _result(candidates: list[dict], answers: dict[str, str], ctx: dict, start_count: int) -> dict:
    ranked = _rank(candidates, ctx)[:MAX_RESULTS]
    qualification = _qualification(answers, ranked, ctx)
    result = {
        "type": "result",
        "summary": (t(ctx["lang"], "summary_many", n=len(candidates), total=start_count) if len(candidates) > 1
                    else t(ctx["lang"], "summary_one", total=start_count)),
        "recommendations": [
            {
                "product_id": p["product_id"],
                "reference": p["reference"],
                "name": p["name"],
                "family": p["family"],
                "family_label": product_text(ctx["lang"], "family", p),
                "sensory": p["sensory"],
                "explanation": _explanation(p, answers, ctx),
                "checks": _checks(p, answers, ctx),
                "warnings": _warnings(p, ctx),
                "orderable": status_code(p) == "disponible",
            }
            for p in ranked
        ],
        "qualification": qualification,
        "sample": {
            "advice": t(ctx["lang"], "sample_ok" if qualification["qualified"] else "sample_todo"),
            "policy": t(ctx["lang"], "sample_policy"),
        },
    }
    if answers.get("masquant") == "oui":
        masker = next(p for p in products().values() if is_complement(p))
        result["complement"] = {
            "product_id": masker["product_id"], "reference": masker["reference"], "name": masker["name"],
            "explanation": t(ctx["lang"], "complement", profile=product_text(ctx["lang"], "profile", masker),
                             dosage=product_text(ctx["lang"], "dosage", masker)),
        }
    return result


# Ordre de priorité pour nommer le critère bloquant (même ordre que unmet_reason des KPI).
BLOCKING_ORDER = ["allergenes", "certification", "procede", "marche", "naturalite", "sucrosite", "intensite",
                  "profil"]


def _expert(ctx: dict, start: list[dict], answers: dict[str, str]) -> dict:
    """Aucune référence : le critère qui bloque, et ce qui conviendrait sans lui."""
    asked = {k: v for k, v in answers.items() if k in QUESTION_BY_KEY and v != ANY}
    alternatives = []
    for key in BLOCKING_ORDER:
        if key not in asked:
            continue
        relaxed, _ = _filter(start, {k: v for k, v in asked.items() if k != key}, ctx)
        if relaxed:
            best = _rank(relaxed)[0]
            alternatives.append({
                "without": key,
                "without_label": _answer_label(key, asked[key], ctx),
                "product_id": best["product_id"], "reference": best["reference"], "name": best["name"],
                "text": t(ctx["lang"], "alt_text", criterion=_answer_label(key, asked[key], ctx),
                          name=best["name"], reference=best["reference"]),
            })
    blocking = alternatives[0]["without"] if alternatives else None
    if not start:
        summary = t(ctx["lang"], "expert_no_product")
    else:
        criteria = ", ".join(_answer_label(k, v, ctx) if ctx["lang"] == "de" else _lower_first(_answer_label(k, v, ctx))
                             for k, v in asked.items())
        summary = t(ctx["lang"], "expert_summary", criteria=criteria)
    return {
        "type": "expert",
        "summary": summary,
        "message": t(ctx["lang"], "expert_message"),
        "unmet_reason": UNMET_REASON.get(blocking, "no_match") if blocking else "no_match",
        "alternatives": alternatives,
        "answers": answers,
    }


# ---------------------------------------------------------------------------
# Lecture d'un brief libre : pré-remplit les réponses pour ne pas reposer de question
# ---------------------------------------------------------------------------

# Mots de l'univers en français, anglais et allemand (texte sans accents ni majuscules).
FLAVOR_WORDS = re.compile(
    r"\barome|\bgout\b|\bsaveur|aliment|boisson|yaourt|biscuit|shake|soda|glace\b"
    r"|flavou?r|\btaste|\bdrink|beverage|yog(h)?urt|\baroma\b|geschmack|getrank|joghurt|\bkeks|lebensmittel")
FRAGRANCE_WORDS = re.compile(
    r"\bparfum|fragrance|senteur|odeur|savon|lessive|bougie|gel douche|shampo|creme visage"
    r"|\bscent|perfume|\bsoap|detergent|candle|shower|\bduft|seife|waschmittel|kerze|dusch")

# Contraintes exprimées dans les trois langues.
FOOD_ALLERGEN_FREE = {
    "lait": r"sans (lait|lactose)|lactose[- ]?free|dairy[- ]?free|milk[- ]?free|without (milk|lactose)"
            r"|laktosefrei|milchfrei|ohne (milch|laktose)",
    "fruits_a_coque": r"sans (fruits? a coque|noisette|amande|noix)|nut[- ]?free|without nuts|nussfrei|ohne nusse",
    "gluten": r"sans gluten|gluten[- ]?free|glutenfrei|ohne gluten",
}
FRAGRANCE_ALLERGEN_FREE = (r"sans allergene|peaux? sensibles?|hypoallergen|bebe|allergen[- ]?free|no allergens?"
                           r"|sensitive skin|\bbaby|allergenfrei|ohne allergene|empfindliche haut")
CERTIFICATION_WORDS = {"vegan": r"\bvegan", "halal": r"\bhalal\b", "casher": r"\bcasher\b|\bkosher\b|\bkoscher\b",
                       "bio": r"\bbio\b|\borganic\b|biologique", "ecolabel": r"ecolabel"}
PROCESS_WORDS = {
    "cuisson": r"cuisson|\bcuit|four\b|\bbaked|\bbaking|\boven\b|gebacken|\bbacken|\bofen\b",
    "chaleur": r"pasteuris|\buht\b",
    "edulcorants": r"edulcorant|stevia|sucralose|sweetener|susstoff",
}
FAMILY_EXTRA_FORMS = {"Frais": ["fraiche", "fraiches", "fresh", "frisch"]}
# Masquant d'arrière-goût de protéine : refus explicite d'abord, puis demande.
MASKING_NO = r"sans masquant|pas de masquant|no mask|without mask|ohne maskier"
MASKING_YES = (r"masquant|masquer|arriere[- ]gout|amertume des proteines|masking|\bmask\b|aftertaste"
               r"|bitterness of (the )?protein|maskier|nachgeschmack"
               r"|(cache|couvre|neutralise|attenue)\w* (le |la |l')?(gout|amertume|note)s? (de |des |du )?(la |l')?protein"
               r"|(hide|cover|neutrali[sz]e)\w* (the )?protein (taste|flavou?r|bitterness)"
               r"|proteingeschmack (uberdeck|kaschier|neutralisier)")
NATURAL_100 = r"100 ?% (naturel|natural|naturlich)"
NATURAL = r"\bnaturel|\bnatural\b|\bnaturlich"
INTENSE = r"longue tenue|remanen|intense|puissant|long[- ]lasting|\bstrong\b|langanhaltend|intensiv|kraftig"
SUBTLE = r"discret|subtil|leger\b|legere|\bsubtle\b|\blight\b|dezent|\bleicht"


def _variants(kind: str, value: str) -> list[str]:
    """Un texte du catalogue et ses traductions, sans accents (pour lire un brief en anglais ou en allemand)."""
    names = [value]
    entry = _translations().get(kind, {}).get(value)
    if entry:
        names += [entry["en"], entry["de"]]
    return [plain(n) for n in names]


@lru_cache(maxsize=1)
def _translations() -> dict:
    from agent_i18n import catalogue
    return catalogue()


def parse_brief(brief: str) -> dict:
    """Lit un brief libre (français, anglais ou allemand) et pré-remplit les réponses."""
    text = plain(brief)
    flavor, fragrance = bool(FLAVOR_WORDS.search(text)), bool(FRAGRANCE_WORDS.search(text))
    universe = "flavor" if flavor and not fragrance else "fragrance" if fragrance and not flavor else None
    if universe is None:
        # « Quelque chose de proche de FLV-208 » : l'univers est celui du produit cité.
        cited = cited_product(brief)
        universe = cited["universe"] if cited else None

    application = None
    universes = [universe] if universe else list(UNIVERSE_LABELS)
    for u in universes:
        apps = {a for p in products().values() if p["universe"] == u for a in p["applications_list"]}
        names = sorted(((name, a) for a in apps for name in _variants("application", a)),
                       key=lambda item: len(item[0]), reverse=True)
        found = next((a for name, a in names if re.search(rf"\b{re.escape(name)}", text)), None)
        if found:
            universe = u
            families = app_applications.families_of(found, u)
            application = families[0] if families else f"{OTHER}:{found}"
            break
    if application is None:
        # Sinon, les mots par lesquels l'application reconnaît chaque famille, ou le nom
        # traduit de la famille (« face care », « Milchprodukt »).
        for u in universes:
            label = next((label for label, rule in app_applications.APP_CLIENT_WORDS[u] if rule.search(text)), None)
            label = label or next((label for label, _ in app_applications.APP_FAMILIES[u]
                                   if any(re.search(rf"\b{re.escape(n)}", text)
                                          for n in _variants("app_family", label)[1:])), None)
            if label:
                universe, application = u, label
                break

    answers = apply_brief_cues(brief, universe, brief_cues())
    return {"universe": universe, "application": application, "answers": answers}


# Mots des profils qui décrivent une sensation, pas un ingrédient : « amertume » ne
# désigne pas la famille Agrume parce que Citron Yuzu a une « amertume douce ».
DESCRIPTOR_WORDS = {
    "amertume", "acidite", "legere", "douce", "notes", "effet", "discret", "grillee", "piquant",
    "bitterness", "acidity", "light", "gentle", "slight", "effect", "subtle", "spiciness", "cooling",
    "bitterkeit", "saure", "leichte", "leichter", "leichtes", "sanfte", "dezenter", "schaerfe", "kuehleffekt",
}


@lru_cache(maxsize=1)
def _ingredients() -> dict[str, set[str]]:
    """Mots du nom et du profil de chaque produit, dans les trois langues (5 lettres et plus).

    En composition, l'allemand perd souvent le « e » final (« Erdbeere » -> « Erdbeeraroma ») :
    la forme sans « e » est ajoutée.
    """
    result = {}
    for p in products().values():
        if is_complement(p):
            continue
        profiles = [p["name"], p["profile"]] + [
            _translations()["profile"][p["product_id"]][lang] for lang in ("en", "de")]
        words = set(re.findall(r"[a-z]{5,}", plain(" ".join(profiles)))) - DESCRIPTOR_WORDS
        result[p["product_id"]] = words | {w[:-1] for w in words if w.endswith("e") and len(w) >= 7}
    return result


def ingredient_matches(brief: str) -> set[str]:
    """Produits dont le nom ou le profil contient un ingrédient cité par le brief (fr, en, de).

    Mot identique, ou mot composé allemand qui commence par l'ingrédient suivi d'un autre
    mot (« Vanille|aroma ») ; « frais|e » n'est pas un mot composé.
    """
    words = set(re.findall(r"[a-z]{5,}", plain(brief)))
    return {pid for pid, stems in _ingredients().items()
            if any(word == stem or (word.startswith(stem) and len(word) - len(stem) >= 4)
                   for word in words for stem in stems)}


def answer_errors(universe: str | None, application: str | None, answers: dict[str, str]) -> list[str]:
    """Réponses impossibles (clé ou valeur inconnue) : erreur claire plutôt qu'un faux « expert »."""
    if universe not in UNIVERSE_LABELS:
        return [] if not answers else ["Précisez « universe » (flavor ou fragrance) avant de donner des réponses."]
    ctx = {"universe": universe, "application": application or "", "lang": "fr"}
    pool = [p for p in products().values() if p["universe"] == universe and not is_complement(p)]
    errors = []
    for key, value in answers.items():
        question = QUESTION_BY_KEY.get(key)
        if question is None:
            errors.append(f"Question inconnue « {key} » : {', '.join(QUESTION_BY_KEY)}.")
            continue
        values = [o.value for o in question.options(pool, ctx)]
        if value not in values:
            errors.append(f"Réponse inconnue « {value} » pour « {key} » : {', '.join(values)}.")
    return errors


# ---------------------------------------------------------------------------
# Règles de lecture d'un brief, sous forme de données (livrées à l'application)
# ---------------------------------------------------------------------------

UNKNOWN = "unknown"


@lru_cache(maxsize=1)
def brief_cues() -> dict:
    """Les règles qui pré-remplissent les réponses à partir d'un brief, en données.

    parse_brief les applique ; le pack de données les livre à l'application pour qu'elle
    ne repose pas une question à laquelle le brief répond déjà. Expressions régulières
    compatibles JavaScript, appliquées au texte en minuscules sans accents.

    - `rules` : pour chaque clé, la première règle de la liste qui s'applique à l'univers
      du brief (`universes`, `unknown` = univers pas encore connu) et dont `pattern`
      trouve une correspondance donne la réponse ; les règles suivantes de cette clé sont
      ignorées.
    - Une réponse pré-remplie qui n'est pas une option de la question pour le produit
      choisi (« édulcorants » pour une boisson protéinée) est ignorée : la question est
      alors posée normalement.
    - `ingredients` : si aucune règle n'a donné le profil, chaque mot du brief (5 lettres
      et plus) égal à un ingrédient, ou mot composé qui commence par lui suivi de 4 lettres
      au moins, désigne ses familles ; le profil est retenu s'il n'y en a qu'une.
    """
    both = ["flavor", "fragrance", UNKNOWN]
    rules = [{"key": "masquant", "value": "non", "pattern": MASKING_NO, "universes": ["flavor", UNKNOWN]},
             {"key": "masquant", "value": "oui", "pattern": MASKING_YES, "universes": ["flavor", UNKNOWN]},
             {"key": "allergenes", "value": "aucun_declare", "pattern": FRAGRANCE_ALLERGEN_FREE,
              "universes": ["fragrance"]}]
    rules += [{"key": "allergenes", "value": allergen, "pattern": pattern, "universes": ["flavor", UNKNOWN]}
              for allergen, pattern in FOOD_ALLERGEN_FREE.items()]
    # Chaque réponse n'existe que dans l'univers où la question la propose.
    cert_universes = {"vegan": both, "ecolabel": ["fragrance", UNKNOWN]}
    rules += [{"key": "certification", "value": cert, "pattern": pattern,
               "universes": cert_universes.get(cert, ["flavor", UNKNOWN])}
              for cert, pattern in CERTIFICATION_WORDS.items()]
    rules += [{"key": "procede", "value": process, "pattern": pattern, "universes": ["flavor", UNKNOWN]}
              for process, pattern in PROCESS_WORDS.items()]
    # « 100 % naturel » : mention d'étiquette pour un arôme ; pour une fragrance, l'option
    # la plus exigeante du catalogue est « au moins 50 % d'origine naturelle ».
    rules += [{"key": "naturalite", "value": "100", "pattern": NATURAL_100, "universes": ["flavor", UNKNOWN]},
              {"key": "naturalite", "value": "50", "pattern": NATURAL_100, "universes": ["fragrance"]},
              {"key": "naturalite", "value": "naturel", "pattern": NATURAL, "universes": ["flavor"]},
              {"key": "intensite", "value": "forte", "pattern": INTENSE, "universes": both},
              {"key": "intensite", "value": "faible", "pattern": SUBTLE, "universes": both}]
    for country in sorted({m for p in products().values() for m in markets(p)}):
        names = "|".join(js_escape(name) for name in _variants("country", country))
        rules.append({"key": "marche", "value": country, "pattern": rf"\b({names})\b", "universes": both})
    pool = [p for p in products().values() if not is_complement(p)]
    # Un produit cité par sa référence ou son nom (« proche de Pêche Abricot FLV-208 ») donne
    # son profil : ces règles passent avant celles des familles.
    for p in sorted(pool, key=lambda p: p["product_id"]):
        rules.append({"key": "profil", "value": p["family"], "pattern": product_pattern(p),
                      "universes": [p["universe"], UNKNOWN]})
    for family in sorted({p["family"] for p in pool}):
        universes = sorted({p["universe"] for p in pool if p["family"] == family}) + [UNKNOWN]
        names = _variants("family", family) + FAMILY_EXTRA_FORMS.get(family, [])
        alternatives = "|".join(
            rf"{js_escape(name)}{'' if name.endswith('s') else '(e|s|es|er|en|em)?'}" for name in names)
        rules.append({"key": "profil", "value": family, "pattern": rf"\b({alternatives})\b",
                      "universes": universes})
    ingredients: dict[str, dict[str, list[str]]] = {"flavor": {}, "fragrance": {}}
    for pid, stems in _ingredients().items():
        product = products()[pid]
        for stem in stems:
            families = ingredients[product["universe"]].setdefault(stem, [])
            if product["family"] not in families:
                families.append(product["family"])
    return {
        "normalize": "minuscules, sans accents (NFD puis suppression des diacritiques)",
        "rules": rules,
        "ingredients": {u: {stem: sorted(f) for stem, f in sorted(m.items())} for u, m in ingredients.items()},
        "ingredient_rule": {"min_length": 5, "compound_min_rest": 4},
    }


def apply_brief_cues(brief: str, universe: str | None, cues: dict) -> dict[str, str]:
    """Implémentation de référence des règles `brief_cues` (l'application fait de même)."""
    text = plain(brief)
    scope = universe or UNKNOWN
    answers: dict[str, str] = {}
    for rule in cues["rules"]:
        if rule["key"] in answers or scope not in rule["universes"]:
            continue
        if re.search(rule["pattern"], text):
            answers[rule["key"]] = rule["value"]
    if "profil" not in answers:
        minimum, rest = cues["ingredient_rule"]["min_length"], cues["ingredient_rule"]["compound_min_rest"]
        words = set(re.findall(rf"[a-z]{{{minimum},}}", text))
        families: set[str] = set()
        for u in ([universe] if universe else ["flavor", "fragrance"]):
            for stem, stem_families in cues["ingredients"][u].items():
                if any(word == stem or (word.startswith(stem) and len(word) - len(stem) >= rest) for word in words):
                    families.update(stem_families)
        if len(families) == 1:
            answers["profil"] = families.pop()
    return answers


REGEX_SPECIALS = set(r"\^$.|?*+()[]{}/")


def js_escape(text: str) -> str:
    """Échappe seulement les caractères spéciaux des expressions régulières : le motif reste
    valide en Python et en JavaScript, y compris avec le drapeau « u » (ni tiret ni espace
    échappés)."""
    return "".join("\\" + char if char in REGEX_SPECIALS else char for char in text)


def product_pattern(product: dict) -> str:
    """Référence commerciale, identifiant interne ou nom du produit, en mot entier."""
    names = [product["reference"], product["product_id"], product["name"]]
    return r"\b(" + "|".join(js_escape(plain(n)) for n in names) + r")\b"


def cited_product(brief: str) -> dict | None:
    """Le produit du catalogue cité dans le brief (« proche de Pêche Abricot FLV-208 »), s'il y
    en a un seul."""
    text = plain(brief)
    found = [p for p in products().values() if not is_complement(p) and re.search(product_pattern(p), text)]
    return found[0] if len(found) == 1 else None

