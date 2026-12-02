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
    "SMP-011": ("profil",),              # trop sucré, le miel écrase le néroli
    "SMP-014": ("profil",),              # yuzu trop amer
    "SMP-016": ("intensite",),           # parfum trop discret
}

FAQ_SAMPLES = (
    "Échantillon gratuit jusqu'à 2 kg par version ; versions V1 à V3 incluses, "
    "350 € par version à partir de la V4."
)


def plain(text: object) -> str:
    return app_applications.plain(str(text or ""))


# ---------------------------------------------------------------------------
# Catalogue et données
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def products() -> dict[str, dict]:
    result = {}
    for p in generate_dataset.products:
        result[p["product_id"]] = {
            **p,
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
    for sample in reworked:
        for key in REWORK_CAUSES.get(sample["sample_id"], ()):
            by_key.setdefault(key, []).append((project_universe[sample["project_id"]], sample["client_feedback"]))
    return {"sent": len(sent), "reworked": len(reworked), "by_key": by_key}


def _rework_sentence(key: str, what: str, universe: str | None = None) -> str:
    stats = rework_stats()
    feedback = stats["by_key"].get(key, [])
    if not feedback:
        return ""
    # Citations de l'univers du client d'abord (un retour sur un arôme pour un arôme).
    ordered = sorted(feedback, key=lambda item: item[0] != universe)
    quotes = " ; ".join(f"« {text.rstrip('.')} »" for _, text in ordered[:2])
    verb = "l'a été" if len(feedback) == 1 else "l'ont été"
    return (f"Dans nos projets, {len(feedback)} des {stats['reworked']} échantillons à retoucher "
            f"{verb} pour {what} ({quotes}).")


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


# Formulation naturelle des familles de l'application dans une phrase.
APP_WORDING = {"Lessive ou entretien": "lessive ou produit d'entretien"}


def _app_label(ctx: dict) -> str:
    app = ctx.get("application") or ""
    if app.startswith(f"{OTHER}:"):
        return app.split(":", 1)[1]
    return APP_WORDING.get(app, app.lower().replace("’", "'"))


def _profil_options(candidates: list[dict], ctx: dict) -> list[Option]:
    by_family: dict[str, list[str]] = {}
    for p in candidates:
        by_family.setdefault(p["family"], []).append(p["name"])
    options = [
        Option(family, f"{family} ({', '.join(names[:2])}{'…' if len(names) > 2 else ''})",
               lambda p, f=family: p["family"] == f)
        for family, names in sorted(by_family.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]
    return options + [Option(ANY, "Je ne sais pas encore : montrez-moi les possibilités", None)]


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
    if ctx["universe"] == "fragrance":
        def alkaline(p):
            rng = ph_range(p)
            return "tensioactif" in plain(p["stability"]) or (rng is not None and rng[0] <= 9 <= rng[1])

        def neutral(p):
            rng = ph_range(p)
            return rng is not None and rng[0] <= 5 and rng[1] >= 7

        options = [
            Option("alcalin", "Base alcaline, pH 9 à 11 (lessive, savon)", alkaline),
            Option("neutre", "Base douce, pH 5 à 7 (gel douche, crème, shampooing)", neutral),
            Option("alcool_cire", "Alcool ou cire (eau de parfum, bougie)",
                   lambda p: bool(re.search(r"eaux de parfum|bougie", plain(p["stability"])))),
        ]
    elif _baked(ctx):
        options = [
            Option("cuisson", "Cuisson au four, 180 °C ou plus", _bake_ok),
            Option("chaleur", "Chauffé sans passer au four (pasteurisation, 90 °C)", _heat_ok),
        ]
    elif "laitier" in plain(ctx.get("application")):
        options = [
            Option("chaleur", "Traitement thermique (pasteurisation, UHT)", _heat_ok),
            Option("acide", "Produit fermenté ou acidifié, pH 4 environ (yaourt)", lambda p: _acid_ok(p, 4.0)),
        ]
    elif "protein" in plain(ctx.get("application")):
        options = [
            Option("chaleur", "Traitement thermique (pasteurisation, UHT)", _heat_ok),
            Option("acide", "Boisson acidifiée, pH 3,5 ou moins", lambda p: _acid_ok(p, 3.5)),
        ]
    else:
        options = [
            Option("acide", "Boisson acide, pH 3 ou moins (soda, citronnade)", _acid_ok),
            Option("chaleur", "Traitement thermique (pasteurisation, UHT)", _heat_ok),
            Option("edulcorants", "Avec édulcorants (sucralose, stévia)", _sweetener_ok),
        ]
    return options + [Option(ANY, "Aucune contrainte de fabrication particulière", None)]


def _procede_text(ctx: dict) -> str:
    if ctx["universe"] == "fragrance":
        return f"Dans quelle base sera utilisé le parfum de votre {_app_label(ctx)} ?"
    if _baked(ctx):
        return f"Votre produit ({_app_label(ctx)}) est-il cuit ou chauffé ?"
    return f"Comment votre produit ({_app_label(ctx)}) est-il fabriqué et conservé ?"


def _procede_why(ctx: dict) -> str:
    if ctx["universe"] == "fragrance":
        ranges = [ph_range(p) for p in products().values() if p["universe"] == "fragrance" and ph_range(p)]
        low, high = min(r[0] for r in ranges), max(r[1] for r in ranges)
        return (f"Chaque fragrance du catalogue n'est stable que sur une plage de pH (de pH {low:g} à "
                f"{high:g} selon la référence) : hors de cette plage, la note se dégrade dans le produit fini.")
    return (_rework_sentence("procede", "un problème de procédé", ctx["universe"])
            + " La stabilité de chaque arôme (pH, chaleur, cuisson) est indiquée sur sa fiche.").strip()


def _allergen_options(candidates: list[dict], ctx: dict) -> list[Option]:
    if ctx["universe"] == "fragrance":
        return [
            Option("aucun_declare", "Oui : aucun allergène parfumant à déclarer (peaux sensibles, bébé)",
                   lambda p: plain(p["allergens"]).startswith("aucun")),
            Option(ANY, "Non : des allergènes déclarés sur l'étiquette sont acceptés", None),
        ]
    present = [a for a in ("lait", "fruits_a_coque", "gluten")
               if any(contains_food_allergen(p, a) for p in products().values() if p["universe"] == "flavor")]
    labels = {"lait": "Sans lait ni lactose", "fruits_a_coque": "Sans fruits à coque", "gluten": "Sans gluten"}
    return [Option(a, labels[a], lambda p, a=a: not contains_food_allergen(p, a)) for a in present] + [
        Option(ANY, "Pas d'exclusion d'allergène", None)
    ]


def _allergen_text(ctx: dict) -> str:
    if ctx["universe"] == "fragrance":
        return "Votre produit doit-il être sans allergène parfumant à déclarer ?"
    return "Votre produit doit-il être exempt d'un allergène ?"


def _allergen_why(ctx: dict) -> str:
    ref = allergen_reference()
    if ctx["universe"] == "fragrance":
        return (f"{len(ref['parfumants']['liste'])} substances parfumantes doivent être déclarées sur "
                "l'étiquette (règlement CE 1223/2009, annexe III). Une crème pour peaux sensibles "
                "l'exige : c'était la contrainte du projet PJ-010.")
    return (f"{len(ref['alimentaires']['liste'])} allergènes doivent être déclarés (règlement UE 1169/2011, "
            "annexe II). Un arôme sur support lacté rend tout le produit incompatible avec une "
            "allégation « sans lactose ».")


def _certification_options(candidates: list[dict], ctx: dict) -> list[Option]:
    if ctx["universe"] == "fragrance":
        values = [("vegan", "Vegan"), ("ecolabel", "Compatible Ecolabel et cosmétique bio")]
    else:
        values = [("vegan", "Vegan"), ("halal", "Halal"), ("casher", "Casher"), ("bio", "Bio")]
    return [Option(v, label, lambda p, v=v: v in certifications(p)) for v, label in values] + [
        Option(ANY, "Aucune certification exigée", None)
    ]


def _certification_why(ctx: dict) -> str:
    projects = generate_dataset.projects
    asked = [pj for pj in projects
             if re.search(r"vegan|halal|casher|bio\b|ecolabel", plain(pj["constraints"]))]
    return (f"{len(asked)} des {len(projects)} projets de notre historique exigeaient une certification : "
            "une référence non certifiée ne peut pas être retenue, même si le goût convient.")


def _market_options(candidates: list[dict], ctx: dict) -> list[Option]:
    countries: dict[str, int] = {}
    for p in candidates:
        for m in markets(p):
            countries[m] = countries.get(m, 0) + 1
    ordered = sorted(countries, key=lambda c: (-countries[c], c))
    return [Option(c, c, lambda p, c=c: c in markets(p)) for c in ordered] + [
        Option(ANY, "Pas encore décidé", None)
    ]


def _market_why(ctx: dict) -> str:
    restricted = [p for p in products().values() if p["universe"] == ctx["universe"] and status_code(p) == "restreint"]
    note = "".join(f" {p['reference']} {p['name']} : {p['status'].split('(')[1].rstrip(')')}." for p in restricted)
    return "Chaque référence n'est autorisée que sur certains marchés." + note


def _naturality_options(candidates: list[dict], ctx: dict) -> list[Option]:
    if ctx["universe"] == "fragrance":
        return [
            Option("50", "Au moins 50 % d'origine naturelle", lambda p: (natural_pct(p) or 0) >= 50),
            Option("25", "Au moins 25 % d'origine naturelle", lambda p: (natural_pct(p) or 0) >= 25),
            Option(ANY, "Peu importe", None),
        ]
    return [
        Option("100", "« Arôme 100 % naturel » sur l'étiquette", lambda p: plain(p["naturalness"]) == "100 % naturel"),
        Option("naturel", "« Arôme naturel » sur l'étiquette",
               lambda p: plain(p["naturalness"]) in {"naturel", "100 % naturel"}),
        Option(ANY, "Peu importe (molécules nature-identiques acceptées)", None),
    ]


def _naturality_why(ctx: dict) -> str:
    if ctx["universe"] == "fragrance":
        values = sorted(natural_pct(p) for p in products().values() if p["universe"] == "fragrance" and natural_pct(p))
        return (f"La part d'origine naturelle des fragrances du catalogue va de {values[0]} % à {values[-1]} %. "
                "Elle conditionne une allégation « naturel » ou un label.")
    return ("La mention d'étiquette en dépend : « 100 % naturel » exige que tout l'arôme vienne de la "
            "source nommée, « naturel » accepte d'autres sources naturelles (FAQ naturalité).")


def _intensity_options(candidates: list[dict], ctx: dict) -> list[Option]:
    if ctx["universe"] == "fragrance":
        labels = {"faible": "Discrète (soin délicat, peau sensible)", "moyenne": "Équilibrée",
                  "forte": "Longue tenue (lessive, linge sec, bougie)"}
    else:
        labels = {"faible": "Légère, en arrière-plan", "moyenne": "Équilibrée", "forte": "Intense, goût marqué"}
    present = {p["intensity"] for p in candidates}
    return [Option(level, labels[level], lambda p, level=level: p["intensity"] == level)
            for level in ("faible", "moyenne", "forte") if level in present] + [
        Option(ANY, "Peu importe", None)
    ]


def _intensity_why(ctx: dict) -> str:
    return (_rework_sentence("intensite", "l'intensité ou la tenue", ctx["universe"])
            + " L'intensité est mesurée au dosage recommandé de chaque fiche.").strip()


def _masking_options(candidates: list[dict], ctx: dict) -> list[Option]:
    return [Option("oui", "Oui : ajouter un masquant à l'échantillon", None),
            Option("non", "Non", None)]


QUESTIONS: list[Question] = [
    Question(
        "profil", "preference",
        lambda ctx: (f"Quel profil de goût voulez-vous pour votre {_app_label(ctx)} ?" if ctx["universe"] == "flavor"
                     else f"Quelle famille olfactive pour votre {_app_label(ctx)} ?"),
        lambda ctx: (_rework_sentence("profil", "le profil", ctx["universe"])
                     + " Le préciser maintenant évite une version d'échantillon.").strip(),
        _profil_options,
    ),
    Question(
        "masquant", "complement",
        lambda ctx: "Votre base protéinée a-t-elle un arrière-goût à masquer (amertume, notes métalliques) ?",
        lambda ctx: _rework_sentence("masquant", "un arrière-goût de protéine", ctx["universe"]).strip()
        or "Les protéines laissent souvent une amertume que l'arôme seul ne couvre pas.",
        _masking_options,
        applies=lambda ctx: ctx["universe"] == "flavor" and "protein" in plain(ctx.get("application")),
    ),
    Question("procede", "requirement", _procede_text, _procede_why, _procede_options),
    Question("allergenes", "requirement", _allergen_text, _allergen_why, _allergen_options),
    Question(
        "certification", "requirement",
        lambda ctx: "Votre produit doit-il porter une certification ?",
        _certification_why, _certification_options,
    ),
    Question(
        "intensite", "preference",
        lambda ctx: ("Quelle intensité de goût recherchez-vous ?" if ctx["universe"] == "flavor"
                     else "Quelle tenue recherchez-vous ?"),
        _intensity_why, _intensity_options,
    ),
    Question(
        "naturalite", "requirement",
        lambda ctx: ("Quelle mention d'origine voulez-vous sur l'étiquette ?" if ctx["universe"] == "flavor"
                     else "Quelle part d'ingrédients d'origine naturelle au minimum ?"),
        _naturality_why, _naturality_options,
    ),
    Question(
        "marche", "requirement",
        lambda ctx: "Dans quel pays lancerez-vous votre produit en premier ?",
        _market_why, _market_options,
    ),
]
QUESTION_BY_KEY = {q.key: q for q in QUESTIONS}

# Code « besoin non couvert » (contrat analytics : unmet_reason) quand une réponse
# élimine toutes les références.
UNMET_REASON = {"allergenes": "allergen", "certification": "certification", "procede": "application",
                "marche": "status", "naturalite": "no_match", "profil": "no_match", "intensite": "no_match"}


# ---------------------------------------------------------------------------
# Univers et produit fini
# ---------------------------------------------------------------------------

def application_options(universe: str) -> list[dict]:
    """Familles de produit fini de l'application, puis « autre produit »."""
    families = [label for label, _ in app_applications.APP_FAMILIES[universe]]
    options = [{"value": label, "label": label,
                "count": len(candidates_for(universe, label))} for label in families]
    options.append({"value": OTHER, "label": "Autre produit", "count": len(other_applications(universe))})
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
         answers: dict[str, str] | None = None, brief: str = "") -> dict:
    """Prochaine étape : une question, ou le résultat (recommandations ou expert)."""
    answers = dict(answers or {})
    if brief:
        parsed = parse_brief(brief)
        universe = universe or parsed["universe"]
        application = application or parsed["application"]
        for key, value in parsed["answers"].items():
            answers.setdefault(key, value)

    if universe not in UNIVERSE_LABELS:
        return {
            "type": "question", "key": "univers", "step": 0, "max_steps": MAX_QUESTIONS,
            "question": "Votre projet concerne-t-il un produit alimentaire ou un produit parfumé ?",
            "why": "Les arômes et les fragrances sont deux catalogues distincts, avec leurs propres règles.",
            "options": [
                {"value": "flavor", "label": "Un arôme pour un produit alimentaire (boisson, yaourt, biscuit…)",
                 "count": len([p for p in products().values() if p["universe"] == "flavor"]), "expert": False},
                {"value": "fragrance", "label": "Une fragrance pour un produit parfumé (savon, lessive, bougie…)",
                 "count": len([p for p in products().values() if p["universe"] == "fragrance"]), "expert": False},
            ],
            "remaining": len(products()),
        }

    if not application:
        return {
            "type": "question", "key": "application", "step": 0, "max_steps": MAX_QUESTIONS,
            "question": ("À quel produit fini votre arôme est-il destiné ?" if universe == "flavor"
                         else "À quel produit fini votre fragrance est-elle destinée ?"),
            "why": "Le produit fini détermine les références possibles : chacune n'est validée que "
                   "pour certaines applications (fiche catalogue).",
            "options": [{**o, "expert": o["count"] == 0} for o in application_options(universe)],
            "remaining": len([p for p in products().values() if p["universe"] == universe]),
        }

    if application == OTHER:
        apps = other_applications(universe)
        return {
            "type": "question", "key": "application", "step": 0, "max_steps": MAX_QUESTIONS,
            "question": "Quel est votre produit ?",
            "why": "Ces produits finis sont couverts par le catalogue en dehors des familles principales.",
            "options": [{"value": f"{OTHER}:{a}", "label": a, "count": len(candidates_for(universe, f"{OTHER}:{a}")),
                         "expert": False} for a in apps],
            "remaining": sum(len(candidates_for(universe, f"{OTHER}:{a}")) for a in apps),
        }

    ctx = {"universe": universe, "application": application}
    start = candidates_for(universe, application)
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
        return f"Profil {value.lower()}"
    question = QUESTION_BY_KEY[key]
    pool = [p for p in products().values() if p["universe"] == ctx["universe"]]
    option = next((o for o in question.options(pool, ctx) if o.value == value), None)
    return option.label if option else value


def _checks(product: dict, answers: dict[str, str], ctx: dict) -> list[dict]:
    """Critères du brief vérifiés sur la fiche (tous respectés : sinon le produit serait écarté)."""
    details = {
        "profil": f"{product['family']} : {product['profile']}",
        "procede": product["stability"],
        "allergenes": product["allergens"],
        "certification": product["certifications"],
        "intensite": f"intensité {product['intensity']}",
        "naturalite": product["naturalness"],
        "marche": f"autorisé : {product['markets']}",
    }
    checks = [{"criterion": "application", "label": _app_label(ctx),
               "detail": f"prévu pour {product['applications']}"}]
    for key, value in answers.items():
        if key in details and value != ANY:
            checks.append({"criterion": key, "label": _answer_label(key, value, ctx), "detail": details[key]})
    return checks


def _warnings(product: dict, ctx: dict) -> list[str]:
    warnings = []
    code = status_code(product)
    if code == "restreint":
        warnings.append(f"Diffusion restreinte : {product['status'].split('(', 1)[1].rstrip(')')}.")
    elif code == "developpement":
        warnings.append("En développement : échantillon possible, pas encore commandable.")
    allergens = plain(product["allergens"])
    if ctx["universe"] == "fragrance" and not allergens.startswith("aucun"):
        warnings.append(f"Allergènes à déclarer sur l'étiquette : {product['allergens']}.")
    if ctx["universe"] == "flavor" and allergens != "aucun":
        warnings.append(f"Allergène à déclarer : {product['allergens']}.")
    return warnings


def _explanation(product: dict, answers: dict[str, str], ctx: dict) -> str:
    parts = [f"{product['name']} ({product['reference']}) : {product['profile']}."]
    kept = [_lower_first(_answer_label(k, v, ctx)) for k, v in answers.items()
            if k in QUESTION_BY_KEY and k not in ("profil", "masquant") and v != ANY]
    if kept:
        parts.append(f"Répond à vos critères : {', '.join(kept)}.")
    parts.append(f"Dosage conseillé : {product['dosage']} ; fabrication en {product['lead_time_days']} jours "
                 f"ouvrés, à partir de {product['moq_kg']} kg ({product['price_eur_kg']} €/kg).")
    return " ".join(parts)


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def _rank(candidates: list[dict]) -> list[dict]:
    order = {"disponible": 0, "restreint": 1, "developpement": 2}
    return sorted(candidates, key=lambda p: (order[status_code(p)], p["lead_time_days"], p["moq_kg"], p["product_id"]))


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
        "message": (f"Les critères à l'origine de {avoided} des {stats['reworked']} retouches d'échantillons "
                    "observées dans nos projets sont vérifiés pour cette recommandation."
                    if avoided else "Votre brief ne précise encore aucune des causes de retouche fréquentes."),
    }


def _result(candidates: list[dict], answers: dict[str, str], ctx: dict, start_count: int) -> dict:
    ranked = _rank(candidates)[:MAX_RESULTS]
    qualification = _qualification(answers, ranked, ctx)
    result = {
        "type": "result",
        "summary": (f"{len(candidates)} référence{'s' if len(candidates) > 1 else ''} sur {start_count} "
                    f"répond{'ent' if len(candidates) > 1 else ''} à votre brief."),
        "recommendations": [
            {
                "product_id": p["product_id"],
                "reference": p["reference"],
                "name": p["name"],
                "family": p["family"],
                "explanation": _explanation(p, answers, ctx),
                "checks": _checks(p, answers, ctx),
                "warnings": _warnings(p, ctx),
                "orderable": status_code(p) == "disponible",
            }
            for p in ranked
        ],
        "qualification": qualification,
        "sample": {
            "advice": ("Brief qualifié : un échantillon de 1 à 2 kg de la référence choisie suffit pour valider."
                       if qualification["qualified"]
                       else "Avant de commander un échantillon, précisez le profil et le procédé de fabrication : "
                            "ce sont les deux premières causes de retouche dans nos projets."),
            "policy": FAQ_SAMPLES,
        },
    }
    if answers.get("masquant") == "oui":
        masker = next(p for p in products().values() if is_complement(p))
        result["complement"] = {
            "product_id": masker["product_id"], "reference": masker["reference"], "name": masker["name"],
            "explanation": f"À associer à l'arôme choisi : {masker['profile']} (dosage {masker['dosage']}).",
        }
    return result


# Ordre de priorité pour nommer le critère bloquant (même ordre que unmet_reason des KPI).
BLOCKING_ORDER = ["allergenes", "certification", "procede", "marche", "naturalite", "intensite", "profil"]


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
                "text": (f"Sans le critère « {_answer_label(key, asked[key], ctx)} », {best['name']} "
                         f"({best['reference']}) conviendrait."),
            })
    blocking = alternatives[0]["without"] if alternatives else None
    if not start:
        summary = "Aucune référence du catalogue n'est prévue pour ce produit."
    else:
        criteria = ", ".join(_lower_first(_answer_label(k, v, ctx)) for k, v in asked.items())
        summary = f"Aucune référence ne réunit tous vos critères ({criteria})."
    return {
        "type": "expert",
        "summary": summary,
        "message": ("Un expert Givaudan peut étudier une création sur mesure : votre brief et vos réponses "
                    "lui sont transmis, sans échantillon commandé à l'aveugle."),
        "unmet_reason": UNMET_REASON.get(blocking, "no_match") if blocking else "no_match",
        "alternatives": alternatives,
        "answers": answers,
    }


# ---------------------------------------------------------------------------
# Lecture d'un brief libre : pré-remplit les réponses pour ne pas reposer de question
# ---------------------------------------------------------------------------

FLAVOR_WORDS = re.compile(r"\barome|\bgout\b|\bsaveur|aliment|boisson|yaourt|biscuit|shake|soda|glace\b")
FRAGRANCE_WORDS = re.compile(r"\bparfum|fragrance|senteur|odeur|savon|lessive|bougie|gel douche|shampo|creme visage")


def parse_brief(brief: str) -> dict:
    text = plain(brief)
    flavor, fragrance = bool(FLAVOR_WORDS.search(text)), bool(FRAGRANCE_WORDS.search(text))
    universe = "flavor" if flavor and not fragrance else "fragrance" if fragrance and not flavor else None

    application = None
    universes = [universe] if universe else list(UNIVERSE_LABELS)
    for u in universes:
        apps = sorted({a for p in products().values() if p["universe"] == u for a in p["applications_list"]},
                      key=len, reverse=True)
        found = next((a for a in apps if re.search(rf"\b{re.escape(plain(a))}", text)), None)
        if found:
            universe = u
            families = app_applications.families_of(found, u)
            application = families[0] if families else f"{OTHER}:{found}"
            break
    if application is None:
        # Sinon, les mots par lesquels l'application reconnaît chaque famille.
        for u in universes:
            label = next((label for label, rule in app_applications.APP_CLIENT_WORDS[u] if rule.search(text)), None)
            if label:
                universe, application = u, label
                break

    answers: dict[str, str] = {}
    for allergen in ("lait", "fruits_a_coque", "gluten"):
        synonyms = food_allergen(allergen)["synonymes"]
        if any(re.search(rf"sans {re.escape(plain(s))}", text) for s in synonyms):
            answers["allergenes"] = allergen
            break
    if universe == "fragrance" and re.search(r"sans allergene|peaux? sensibles?|hypoallergen|bebe", text):
        answers["allergenes"] = "aucun_declare"
    for cert in ("vegan", "halal", "casher", "bio", "ecolabel"):
        if re.search(rf"\b{cert}\b", text):
            answers["certification"] = cert
            break
    if re.search(r"cuisson|\bcuit|four\b", text):
        answers["procede"] = "cuisson"
    elif re.search(r"pasteuris|\buht\b", text):
        answers["procede"] = "chaleur"
    elif re.search(r"edulcorant|stevia|sucralose", text):
        answers["procede"] = "edulcorants"
    if re.search(r"100 % naturel|100% naturel", text):
        answers["naturalite"] = "100"
    elif universe == "flavor" and re.search(r"\bnaturel", text):
        answers["naturalite"] = "naturel"
    if re.search(r"longue tenue|remanen|intense|puissant", text):
        answers["intensite"] = "forte"
    elif re.search(r"discret|subtil|leger\b|legere", text):
        answers["intensite"] = "faible"
    for country in sorted({m for p in products().values() for m in markets(p)}):
        if re.search(rf"\b{plain(country)}\b", text):
            answers["marche"] = country
            break
    pool = [p for p in products().values() if (not universe or p["universe"] == universe) and not is_complement(p)]
    for family in sorted({p["family"] for p in pool}):
        if re.search(rf"\b{plain(family)}", text):
            answers["profil"] = family
            break
    else:
        # Un ingrédient cité (« vanille », « mangue », « lavande ») désigne une famille s'il
        # n'appartient qu'à des références de la même famille.
        words = set(re.findall(r"[a-z]{5,}", text))
        families = {p["family"] for p in pool
                    if words & set(re.findall(r"[a-z]{5,}", plain(f"{p['name']} {p['profile']}")))}
        if len(families) == 1:
            answers["profil"] = families.pop()
    return {"universe": universe, "application": application, "answers": answers}


def answer_errors(universe: str | None, application: str | None, answers: dict[str, str]) -> list[str]:
    """Réponses impossibles (clé ou valeur inconnue) : erreur claire plutôt qu'un faux « expert »."""
    if universe not in UNIVERSE_LABELS:
        return [] if not answers else ["Précisez « universe » (flavor ou fragrance) avant de donner des réponses."]
    ctx = {"universe": universe, "application": application or ""}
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
