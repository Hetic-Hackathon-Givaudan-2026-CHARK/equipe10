"""Brief trop vague : demander le produit fini avant de recommander (V2.3).

« Je cherche un arôme frais » ne dit pas à quoi servira l'arôme : une boisson, un
yaourt et un chewing-gum n'appellent pas les mêmes références (stabilité, dosage,
applications validées). Plutôt que de laisser le LLM proposer au hasard, /ask
répond alors par une question construite depuis le catalogue : les applications
réelles de l'univers demandé.

La question n'est posée que pour une demande de recommandation (« je cherche »,
« avez-vous », « quel arôme »…) qui ne cite ni produit fini, ni produit du
catalogue, ni référence. Toute autre question suit le chemin habituel.
"""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

import rerank
from analytics.catalog import fold, load_products, split_list

# Formulations d'une demande de recommandation, en plus de l'intention
# « product » de rerank.py.
REQUEST_RE = re.compile(
    r"\bje (veux|voudrais|souhaite|recherche)\b|\bque (me )?(conseillez|recommandez|proposez)\b"
    r"|\bvous (auriez|avez) (un|une|des)\b|\bi (need|want|am looking)\b|\blooking for\b"
)
FLAVOR_RE = re.compile(r"\barome|\bflavou?r|\bgout\b|\bsaveur|\btaste\b")
FRAGRANCE_RE = re.compile(r"\bfragrance|\bparfum|\bsenteur|\bodeur|\bscent\b")
REFERENCE_RE = re.compile(r"\b(flv|frg|arm|pr|ord|cmd|pj|cl)-\d", re.IGNORECASE)

# Mots qui désignent un produit fini sans être le libellé exact du catalogue.
SYNONYMS = {
    "flavor": [
        "boisson", "drink", "beverage", "barre", "shake", "lait", "dessert",
        "yogurt", "yoghourt", "ice tea", "iced tea", "cafe", "coffee", "latte", "eau",
        "chewing gum", "gum", "bonbon", "candy", "gateau", "patisserie", "cookie",
        "plat", "soupe", "snack", "creme glacee", "ice cream",
    ],
    "fragrance": [
        "lessive", "laundry", "detergent", "savon", "soap", "nettoyant", "cleaner",
        "menage", "menager", "vaisselle", "creme", "lotion", "sunscreen", "solaire",
        "peaux sensibles", "gel douche", "shower gel", "shampoing", "shampoo",
        "bougie", "candle", "diffuseur", "ambiance", "eau de parfum",
        "eau de toilette", "cosmetique", "lingette", "huile", "brume",
    ],
}

# Nombre d'exemples d'applications cités dans la question de relance.
EXAMPLES = 8


@lru_cache(maxsize=1)
def _catalog() -> dict:
    """Applications par univers (libellés d'origine, les plus courantes d'abord)."""
    products = load_products()
    labels: dict[str, Counter] = {"flavor": Counter(), "fragrance": Counter()}
    names = set()
    for _, product in products.iterrows():
        names.add(fold(product["name"]))
        for application in split_list(product["applications"]):
            labels[product["universe"]][application.strip()] += 1
    terms = {
        universe: {fold(label) for label in counter} | set(SYNONYMS[universe])
        for universe, counter in labels.items()
    }
    pattern = {
        universe: re.compile(
            r"\b(" + "|".join(sorted((re.escape(t).replace(r"\ ", r"[\s-]+") for t in words), key=len, reverse=True))
            + r")s?\b"
        )
        for universe, words in terms.items()
    }
    examples = {
        universe: [label for label, _ in sorted(counter.items(), key=lambda kv: (-kv[1], fold(kv[0])))]
        for universe, counter in labels.items()
    }
    return {"names": names, "pattern": pattern, "examples": examples, "counts": {u: len(c) for u, c in labels.items()}}


def _universe(question: str, domain: str) -> str | None:
    if domain == "fragrance":
        return "fragrance"
    if domain == "dairy_aroma":
        return "flavor"
    flavor, fragrance = bool(FLAVOR_RE.search(question)), bool(FRAGRANCE_RE.search(question))
    if flavor == fragrance:
        return None
    return "flavor" if flavor else "fragrance"


def _examples(universe: str) -> str:
    """Applications les plus courantes, une seule par premier mot (boisson, savon…)."""
    chosen, heads = [], set()
    for label in _catalog()["examples"][universe]:
        head = fold(label).split()[0]
        if head not in heads:
            chosen.append(label)
            heads.add(head)
        if len(chosen) == EXAMPLES:
            break
    return ", ".join(chosen)


def clarification(question: str, domain: str = "all") -> str | None:
    """Question de relance si la demande de recommandation ne cite aucun produit fini.

    Renvoie None quand la question peut suivre le chemin habituel.
    """
    q = fold(question)
    if REFERENCE_RE.search(q):
        return None
    if "product" not in rerank.question_intents(question) and not REQUEST_RE.search(q):
        return None
    catalog = _catalog()
    if any(name in q for name in catalog["names"]):
        return None
    if any(pattern.search(q) for pattern in catalog["pattern"].values()):
        return None

    universe = _universe(q, domain)
    return agent_question(universe)


def agent_question(universe: str | None) -> str:
    """La question de l'agent de qualification (agent.py), mise en phrase pour /ask.

    Même logique que l'application : arôme ou fragrance, puis le produit fini, avec le
    nombre de références du catalogue pour chaque choix et la raison de la question.
    """
    import agent

    if universe in agent.UNIVERSE_LABELS:
        node = agent.step(universe)
        choices = []
        for option in node["options"]:
            if option["value"] == agent.OTHER:
                others = ", ".join(agent.other_applications(universe)[:4])
                choices.append(f"un autre produit ({others}…)")
            else:
                plural = "s" if option["count"] > 1 else ""
                choices.append(f"{option['label'].lower()} ({option['count']} référence{plural})")
        intro = "Pour vous proposer le bon arôme" if universe == "flavor" else "Pour vous proposer la bonne fragrance"
        return (f"{intro} : {node['question'][0].lower()}{node['question'][1:]} "
                f"Par exemple : {', '.join(choices)}. {node['why']}")
    return (
        "Pour vous proposer la bonne référence, pouvez-vous préciser le produit fini ? "
        f"Un arôme pour un produit alimentaire ({_examples('flavor')}…) "
        f"ou une fragrance pour un produit parfumé ({_examples('fragrance')}…) ?"
    )
