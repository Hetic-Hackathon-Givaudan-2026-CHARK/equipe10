"""Précompile l'agent de qualification du brief en un fichier JSON autonome.

L'application parcourt ce fichier sans appel réseau ni modèle d'IA : chaque question
mène, selon la réponse, à la question suivante ou à un résultat (recommandations ou
expert). Le contenu est exactement celui de agent.step() : l'arbre est obtenu en
essayant toutes les réponses possibles.

    python precompile_agent.py          # accroches tirées des fiches (déterministe) : version publiée
    python precompile_agent.py --llm    # essai : accroches rédigées par le LLM local, filtrées

Accroches LLM non publiées : avec qwen2.5:3b, 22 accroches sur 30 passent les contrôles
automatiques, mais la relecture y trouve encore des fautes et des inventions (« sublimerait
la parfum », « boissons végétaliennes », « notes néroliennes »). Une phrase qu'on ne peut pas
défendre ne doit pas être montrée : la version publiée reprend les fiches, mot pour mot.

Sortie : data/agent/agent_precompile.json (format décrit dans docs/AGENT.md).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import date
from pathlib import Path

import agent
import agent_i18n
import app_applications

OUTPUT = Path(__file__).resolve().parent / "data" / "agent" / "agent_precompile.json"
# 1.1 : textes en anglais et en allemand (translations), question de sucrosité, profil sensoriel.
# 1.2 : brief_cues (règles qui pré-remplissent les réponses à partir du brief).
# 1.3 : option « Je ne sais pas encore » à la question du masquant.
FORMAT_VERSION = "1.3"


def _node_id(universe, application, answers) -> str:
    key = json.dumps([universe, application, sorted(answers.items())], ensure_ascii=False)
    return "n" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def build_tree(lang: str = "fr") -> tuple[str, dict, dict]:
    """Toutes les étapes atteignables depuis le début de la conversation (mêmes identifiants
    dans toutes les langues : seuls les textes changent)."""
    nodes: dict[str, dict] = {}
    entries: dict[str, dict] = {}

    def visit(universe, application, answers) -> str:
        node_id = _node_id(universe, application, answers)
        if node_id in nodes:
            return node_id
        node = agent.step(universe, application, answers, lang=lang)
        nodes[node_id] = node
        if node["type"] != "question":
            node.pop("answers", None)
            return node_id
        for option in node["options"]:
            if node["key"] == "univers":
                child = visit(option["value"], None, {})
            elif node["key"] == "application":
                child = visit(universe, option["value"], {})
            else:
                child = visit(universe, application, {**answers, node["key"]: option["value"]})
            option["next"] = child
        return node_id

    root = visit(None, None, {})
    # Points d'entrée : l'application connaît souvent déjà l'univers et le produit fini.
    for universe in agent.UNIVERSE_LABELS:
        question_id = _node_id(universe, None, {})
        by_application = {o["value"]: o["next"] for o in nodes[question_id]["options"] if o["value"] != agent.OTHER}
        for option in nodes[_node_id(universe, agent.OTHER, {})]["options"]:
            by_application[option["value"]] = option["next"]
        entries[universe] = {"application_question": question_id, "by_application": by_application}
    return root, entries, nodes


RADAR_INTENSITY = {"faible": 0, "moyenne": 50, "forte": 100}
RADAR_NATURALNESS = {"100 % naturel": 100, "naturel": 50, "nature-identique": 0}


def radar(p: dict) -> dict:
    """Positions du radar et des curseurs de l'application (lexicon.ts : 0, 50, 100)."""
    natural = agent.natural_pct(p)
    return {
        "warmth": p["sensory"]["fraicheur_chaleur"],
        "sweetness": p["sensory"]["sucrosite"],
        "intensity": RADAR_INTENSITY[p["intensity"]],
        "naturalness": natural if natural is not None else RADAR_NATURALNESS.get(p["naturalness"]),
    }


def product_sheets() -> dict:
    return {
        pid: {
            "reference": p["reference"], "name": p["name"], "universe": p["universe"],
            "family": p["family"], "profile": p["profile"], "applications": p["applications_list"],
            "application_families": p["app_families"], "intensity": p["intensity"],
            "naturalness": p["naturalness"], "certifications": p["certifications"],
            "allergens": p["allergens"], "stability": p["stability"], "dosage": p["dosage"],
            "price_eur_kg": p["price_eur_kg"], "moq_kg": p["moq_kg"],
            "lead_time_days": p["lead_time_days"], "markets": agent.markets(p),
            "status": agent.status_code(p), "status_detail": p["status"],
            "pitch": f"{p['name']} : {p['profile']}. Conçu pour {', '.join(p['applications_list'])}.",
            "pitch_source": "fiche",
            "sensory": p["sensory"],
            "sensory_note": p["sensory_note"],
            "radar": radar(p),
            "translations": {
                lang: {field: agent_i18n.product_text(lang, field, p)
                       for field in ("family", "profile", "stability", "applications", "allergens",
                                     "certifications", "naturalness", "intensity", "markets", "dosage", "status")}
                for lang in ("en", "de")
            },
        }
        for pid, p in agent.products().items()
    }


# --- Accroches rédigées par le LLM local, vérifiées avant d'être gardées ---

PITCH_PROMPT = """Rédige l'accroche d'une fiche produit pour un catalogue professionnel.
Règles : une seule phrase de 12 à 25 mots ; commence par le nom du produit ; décris uniquement
le profil indiqué et une application de la liste ; pas de « Madame », « Monsieur », « vous »
ni « Givaudan » ; aucun chiffre ; aucun mot qui ne vient pas de la fiche.
{sense}

Exemple : « Brise Marine évoque les notes marines, le sel et le bois flotté, idéale pour une lessive. »

Fiche : nom « {name} » ; profil : {profile} ; applications : {applications}.
Accroche :"""

SENSE = {
    "flavor": "C'est un arôme alimentaire : parle de goût, jamais d'odeur ni de parfum.",
    "fragrance": "C'est une fragrance : parle d'odeur ou de senteur, jamais de goût ni de dégustation.",
}
FORBIDDEN = re.compile(r"madame|monsieur|givaudan|\bvous\b|\bvos\b|\bvotre\b|unique|inegal|incroyable")
WRONG_SENSE = {"flavor": re.compile(r"parfum|odeur|senteur|olfact"),
               "fragrance": re.compile(r"degust|savour|gout|saveur|delicieu")}


def _valid_pitch(text: str, sheet: dict) -> bool:
    plain = agent.plain(text)
    allowed = set(re.findall(r"[a-z]{4,}", agent.plain(
        f"{sheet['name']} {sheet['profile']} {' '.join(sheet['applications'])} {sheet['family']}")))
    content = set(re.findall(r"[a-z]{6,}", plain))
    # Les mots longs (6 lettres et plus) doivent presque tous venir de la fiche : pas d'invention.
    foreign = {w for w in content if not any(w[:5] == a[:5] for a in allowed)}
    return (plain.startswith(agent.plain(sheet["name"])) and 40 <= len(text) <= 220
            and not re.search(r"\d", text) and "\n" not in text.strip()
            and not FORBIDDEN.search(plain) and not WRONG_SENSE[sheet["universe"]].search(plain)
            and len(foreign) <= 3)


def add_llm_pitches(sheets: dict) -> None:
    import rag

    for pid, sheet in sheets.items():
        prompt = PITCH_PROMPT.format(name=sheet["name"], profile=sheet["profile"],
                                     applications=", ".join(sheet["applications"]), sense=SENSE[sheet["universe"]])
        for _ in range(3):
            text = rag.chat([{"role": "user", "content": prompt}]).strip().strip('"« »')
            if _valid_pitch(text, sheet):
                sheet["pitch"], sheet["pitch_source"] = text, "llm"
                break
        print(f"{pid} [{sheet['pitch_source']}] {sheet['pitch']}")


def build(llm: bool = False, previous: dict | None = None) -> dict:
    root, entries, nodes = build_tree("fr")
    translations = {}
    for lang in ("en", "de"):
        other_root, _, other_nodes = build_tree(lang)
        assert other_root == root and other_nodes.keys() == nodes.keys()
        translations[lang] = other_nodes
    sheets = product_sheets()
    if llm:
        add_llm_pitches(sheets)
    stats = agent.rework_stats()
    return {
        "format_version": FORMAT_VERSION,
        "generated_on": date.today().isoformat() if previous is None else previous.get("generated_on"),
        "description": (
            "Agent de qualification du brief, précompilé : partir de « root » (ou d'une entrée par univers "
            "et produit fini), afficher la question, suivre « next » de l'option choisie, jusqu'à un nœud "
            "de type « result » (recommandations) ou « expert ». Données synthétiques ; allergènes : "
            "réglementation UE réelle."
        ),
        "languages": list(agent_i18n.LANGS),
        "root": root,
        "entries": entries,
        "nodes": nodes,
        "translations": translations,
        "brief_cues": agent.brief_cues(),
        "products": sheets,
        "evidence": {
            "samples_sent": stats["sent"],
            "samples_reworked": stats["reworked"],
            "reworks_by_question": {k: len(v) for k, v in stats["by_key"].items()},
            "reworks_detail": {k: [text for _, text in v] for k, v in stats["by_key"].items()},
            "sample_policy": agent.FAQ_SAMPLES,
        },
        "settings": {
            "max_questions": agent.MAX_QUESTIONS,
            "max_results": agent.MAX_RESULTS,
            "application_families_source": app_applications.SOURCE,
        },
    }


def strip_generated(data: dict) -> dict:
    """Contenu comparable entre deux générations (sans date ni accroches LLM)."""
    data = json.loads(json.dumps(data))
    data.pop("generated_on", None)
    for sheet in data["products"].values():
        sheet.pop("pitch", None)
        sheet.pop("pitch_source", None)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--llm", action="store_true", help="accroches rédigées par le LLM local")
    args = parser.parse_args()
    previous = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else None
    data = build(llm=args.llm, previous=previous)
    if previous is not None and strip_generated(previous) == strip_generated(data):
        data["generated_on"] = previous.get("generated_on")
    elif data["generated_on"] is None:
        data["generated_on"] = date.today().isoformat()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    kinds: dict[str, int] = {}
    for node in data["nodes"].values():
        kinds[node["type"]] = kinds.get(node["type"], 0) + 1
    print(f"{OUTPUT} : {len(data['nodes'])} étapes ({kinds}), {OUTPUT.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
