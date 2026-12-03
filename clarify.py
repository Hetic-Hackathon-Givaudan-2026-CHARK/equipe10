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


# Un brief écrit comme un nom de produit (« un arôme fraise », « a strawberry flavour »),
# typique d'un chat : c'est une demande de recommandation, même sans « je cherche ».
BRIEF_RE = re.compile(
    r"^(je (cherche|voudrais|veux) |nous cherchons |il (me|nous) faut )?(un|une|des) "
    r"(arome|parfum|fragrance|senteur|odeur|note)\b"
    r"|^(i (need|want|am looking for) )?(a|an|some) (\w+ )?(flavou?r|fragrance|scent|perfume)\b"
    r"|^(ich (suche|brauche) )?(ein|eine|einen) (\w+)?(aroma|duft|parfum)"
)

# Réponse « autre produit » à la question du produit fini, dans les trois langues.
OTHER_RE = re.compile(r"^\W*(un |une |an? |ein |eine )?(autre|other|andere)s?( produit| product| produkt)?\W*$")


def is_other_answer(text: str) -> bool:
    return bool(OTHER_RE.search(fold(text)))


def build_brief(question: str, history: list[dict] | None = None) -> str:
    """Le brief complet d'une conversation : les messages du client, dans l'ordre.

    « un arôme fraise » puis « pour un yaourt » donnent « un arôme fraise pour un yaourt ».
    Une réponse « autre » ne porte pas d'information sur le produit : elle n'entre pas dans le brief.
    """
    said = [m["content"].strip() for m in (history or []) if m.get("role") == "user"] + [question.strip()]
    return " ".join(text for text in said if text and not is_other_answer(text))


def clarification(question: str, domain: str = "all", last_answer: str | None = None) -> str | None:
    """Question de relance si la demande de recommandation ne cite aucun produit fini.

    `question` est le brief (toute la conversation), `last_answer` le dernier message du
    client : s'il a répondu « autre », on lui demande son produit précis.
    Renvoie None quand la question peut suivre le chemin habituel.
    """
    import agent

    q = fold(question)
    if REFERENCE_RE.search(q):
        return None
    intents = rerank.question_intents(question)
    if intents & {"project", "sample", "order", "faq"}:
        return None
    if "product" not in intents and not REQUEST_RE.search(q) and not BRIEF_RE.search(q) \
            and not (last_answer and is_other_answer(last_answer)):
        return None
    catalog = _catalog()
    if any(name in q for name in catalog["names"]):
        return None
    if any(pattern.search(q) for pattern in catalog["pattern"].values()):
        return None
    # Mêmes règles que l'agent et l'application pour reconnaître un produit fini.
    if agent.parse_brief(question)["application"]:
        return None

    universe = _universe(q, domain)
    if last_answer and is_other_answer(last_answer) and universe:
        return other_product_question(universe)
    return agent_question(universe)


def other_product_question(universe: str) -> str:
    """Après « autre produit » : la question de l'agent sur le produit précis, avec les
    produits finis du catalogue hors des familles principales."""
    import agent

    node = agent.step(universe, agent.OTHER)
    choices = []
    for option in node["options"]:
        plural = "s" if option["count"] > 1 else ""
        choices.append(f"{option['label']} ({option['count']} référence{plural})")
    return f"{node['question']} Par exemple : {', '.join(choices)}. {node['why']}"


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
