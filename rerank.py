"""Reclassement des résultats de recherche.

La recherche vectorielle (ou lexicale) renvoie des documents proches de la
question, mais confond souvent des documents qui parlent des mêmes choses :
un projet et le produit qu'il utilise, une commande et une autre du même
client… Ce module réordonne une liste de candidats avec deux règles simples
et explicables :

1. Référence exacte : si la question cite une référence (ORD-2026-007,
   FRG-108, PJ-003…), le document dont c'est la référence principale
   (elle apparaît dans son en-tête) passe devant.
2. Type de question : quelques tournures indiquent le type de document
   recherché (« où en est » → projet, « je cherche » → produit, « retour sur
   l'échantillon » → échantillon, « statut de la commande » → commande).
   Le bonus est faible : il départage des documents proches sans écraser
   la similarité.
3. Règles du catalogue : si un brief nomme un produit fini (« gel douche »,
   « yaourt ») hors suivi de projet, de commande ou d'échantillon, les fiches
   produit prévues pour ce produit fini passent devant ; si le brief nomme
   aussi un profil (« solaire », « vanille »), celles de ce profil aussi, et
   celles dont le profil contient l'ingrédient cité (« fraise », « strawberry »,
   « Erdbeere » : les fiches sont traduites en anglais et en allemand).
   La recherche comprend le sens des mots ; cette règle lui apprend ce que
   le catalogue sait (applications validées de chaque fiche).

Les règles sont génériques et n'ont pas été réglées cas par cas ; leur effet
est mesuré sur les 30 cas de référence ET sur 10 cas inédits.
"""

from __future__ import annotations

import re
import unicodedata

# Nombre de candidats examinés = top_k × CANDIDATE_FACTOR.
CANDIDATE_FACTOR = 5
REFERENCE_BONUS = 0.5
TYPE_BONUS = 0.1
APPLICATION_BONUS = 0.15
PROFILE_BONUS = 0.1
INGREDIENT_BONUS = 0.05
COMPLEMENT_BONUS = 0.1       # masquant demandé : il remonte, derrière l'arôme principal
INCOMPATIBLE_PENALTY = 0.4   # fiche qui ne tient pas une contrainte du brief, s'il existe une alternative conforme
# Nombre de caractères du début du document où une référence est « principale ».
HEADER_LENGTH = 80

REFERENCE_RE = re.compile(
    r"\b(ORD-\d{4}-\d{3}|CMD-\d{4}-\d{3}|(?:FRG|FLV|ARM)-\d{3}|PJ-\d{3}|SMP-\d{3}|CL-\d{3}|RM-\d{3})\b",
    re.IGNORECASE,
)

# Tournures (sans accents, en minuscules) -> type de document attendu.
INTENT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("project", re.compile(r"\bou en est\b|\bavancement\b|\bprojet\b|\bproject\b|prochain echantillon|combien de versions")),
    ("sample", re.compile(r"\b(retour|avis|note|feedback)\b.*\bechantillon|\bechantillon\b.*\b(retour|avis|note|valide)|\bv[1-9]\b.*\bechantillon|premiere version")),
    ("order", re.compile(r"\b(statut|montant|livree?|expediee?|annulee?|en cours)\b.*\bcommande\b|\bcommande\b.*\b(statut|montant|livree?|expediee?|annulee?|en cours)\b")),
    ("product", re.compile(r"\bje cherche\b|\bavez-vous\b|\bproposez\b|\bconvien|\bquel arome\b|\bquelle fragrance\b|\bwhich (fragrance|flavou?r)\b")),
]

# Ces tournures désignent une règle générale de la plateforme, pas un dossier précis.
GENERAL_RULE_RE = re.compile(r"\bcomment\b|\bpasser une commande\b|\bremise\b|\binclus|\bcombien coute\b|\bgratuit")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def question_intents(question: str) -> set[str]:
    """Types de documents suggérés par la formulation de la question."""
    q = normalize(question)
    if GENERAL_RULE_RE.search(q):
        return {"faq"}
    return {doc_type for doc_type, pattern in INTENT_PATTERNS if pattern.search(q)}


def question_references(question: str) -> set[str]:
    return {ref.upper() for ref in REFERENCE_RE.findall(question)}


def rerank(question: str, candidates: list[dict], top_k: int) -> list[dict]:
    """Réordonne des candidats {doc_id, document_type, text, score} et garde top_k.

    Le score d'origine (similarité) est conservé ; chaque candidat reçoit
    rank_score = score + bonus, qui est la valeur utilisée pour le tri.
    """
    references = question_references(question)
    intents = question_intents(question)
    catalogue = catalogue_match(question, references, intents)

    def boosted(candidate: dict) -> float:
        bonus = 0.0
        header = candidate["text"][:HEADER_LENGTH].upper()
        if references and any(ref in header for ref in references):
            bonus += REFERENCE_BONUS
        if candidate.get("document_type") in intents:
            bonus += TYPE_BONUS
        if catalogue and candidate.get("document_type") == "product":
            product_id = candidate.get("doc_id", "").removeprefix("product_")
            if product_id in catalogue["application"]:
                bonus += APPLICATION_BONUS
                if product_id in catalogue["profile"]:
                    bonus += PROFILE_BONUS
                if product_id in catalogue["ingredient"]:
                    bonus += INGREDIENT_BONUS
            if product_id in catalogue["complement"]:
                bonus += COMPLEMENT_BONUS
            if product_id in catalogue["incompatible"]:
                bonus -= INCOMPATIBLE_PENALTY
        return candidate["score"] + bonus

    ranked = [dict(c, rank_score=round(boosted(c), 4)) for c in candidates]
    return sorted(ranked, key=lambda c: c["rank_score"], reverse=True)[:top_k]


def catalogue_match(question: str, references: set[str], intents: set[str]) -> dict | None:
    """Fiches prévues pour le produit fini (et le profil) nommés par un brief, ou None.

    Ne s'applique ni à une référence exacte ni à un suivi (projet, échantillon,
    commande) ni à une règle générale : seulement à une demande de produit.
    """
    if references or intents & {"project", "sample", "order", "faq"}:
        return None
    import agent  # import tardif : le catalogue n'est lu que si besoin

    parsed = agent.parse_brief(question)
    if not parsed["application"]:
        return None
    universe, answers = parsed["universe"], parsed["answers"]
    candidates = agent.candidates_for(universe, parsed["application"])
    profile = answers.get("profil")
    ctx = {"universe": universe, "application": parsed["application"], "lang": "fr"}
    pool = [p for p in agent.products().values() if p["universe"] == universe]
    # Contraintes explicites du brief : une fiche qui ne les tient pas descend.
    incompatible = set()
    for key in ("allergenes", "certification"):
        constraint = agent.QUESTION_BY_KEY[key]
        option = next((o for o in constraint.options(pool, ctx) if o.value == answers.get(key)), None)
        if option is not None and option.match is not None:
            incompatible |= {p["product_id"] for p in pool if not option.match(p)}
    # Une fiche incompatible ne descend que s'il existe une alternative conforme pour ce
    # produit fini ; sinon (aucune bougie sans allergène, par exemple) le classement ne change
    # pas : l'application signale la non-conformité et propose l'expert.
    application_ids = {p["product_id"] for p in candidates}
    if not application_ids - incompatible:
        incompatible = set()
    complement = ({p["product_id"] for p in pool if agent.is_complement(p)}
                  if answers.get("masquant") == "oui" else set())
    return {
        "application": {p["product_id"] for p in candidates},
        "profile": {p["product_id"] for p in candidates if p["family"] == profile},
        "ingredient": agent.ingredient_matches(question),
        "complement": complement,
        "incompatible": incompatible,
    }


def catalogue_targets(question: str) -> set[str]:
    """Fiches que la recherche doit examiner même si la similarité ne les a pas retenues :
    celles du produit fini et du profil cités (ou du produit fini seul s'il y en a peu),
    et le masquant demandé. Ainsi un brief en anglais ou en allemand, ou une recherche sans
    IA (mode léger), retrouve quand même les fiches que le catalogue désigne."""
    catalogue = catalogue_match(question, question_references(question), question_intents(question))
    if not catalogue:
        return set()
    targets = catalogue["profile"] or (catalogue["application"] if len(catalogue["application"]) <= 5 else set())
    return (targets | catalogue["complement"]) - catalogue["incompatible"]
