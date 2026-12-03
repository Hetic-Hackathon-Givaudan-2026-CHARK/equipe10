"""Textes de l'agent en français, anglais et allemand (l'application parle les trois).

- `TEXTS` : les phrases de l'agent, avec des champs à remplir ({n}, {name}…).
- `catalogue_text()` : les textes du catalogue (profils, stabilité, allergènes…), traduits
  à partir de data/reference/i18n_catalogue.json. Les règles de l'agent travaillent
  toujours sur les fiches françaises : seule la phrase affichée est traduite.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

LANGS = ("fr", "en", "de")
CATALOGUE_PATH = Path(__file__).resolve().parent / "data" / "reference" / "i18n_catalogue.json"

QUOTES = {"fr": ("« ", " »"), "en": ("“", "”"), "de": ("„", "“")}

TEXTS: dict[str, dict[str, str]] = {
    # --- Pourquoi : retouches d'échantillons ---
    "rework": {
        "fr": "Dans nos projets, {n} des {total} échantillons à retoucher {verb} pour {what} ({quotes}).",
        "en": "In our projects, {n} of the {total} reworked samples {verb} sent back because of {what} ({quotes}).",
        "de": "In unseren Projekten {verb} {n} der {total} nachgebesserten Muster wegen {what} überarbeitet werden ({quotes}).",
    },
    "rework_verb_one": {"fr": "l'a été", "en": "was", "de": "musste"},
    "rework_verb_many": {"fr": "l'ont été", "en": "were", "de": "mussten"},
    "what_procede": {"fr": "un problème de procédé", "en": "a processing issue", "de": "eines Verarbeitungsproblems"},
    "what_profil": {"fr": "le profil", "en": "the profile", "de": "des Profils"},
    "what_intensite": {"fr": "l'intensité ou la tenue", "en": "intensity or longevity", "de": "der Intensität oder Haftung"},
    "what_masquant": {"fr": "un arrière-goût de protéine", "en": "a protein aftertaste", "de": "eines Proteinnachgeschmacks"},
    "what_sucrosite": {"fr": "une sucrosité mal dosée", "en": "poorly balanced sweetness", "de": "unpassender Süße"},

    # --- Univers et produit fini ---
    "q_univers": {
        "fr": "Votre projet concerne-t-il un produit alimentaire ou un produit parfumé ?",
        "en": "Is your project a food product or a scented product?",
        "de": "Geht es in Ihrem Projekt um ein Lebensmittel oder ein parfümiertes Produkt?",
    },
    "why_univers": {
        "fr": "Les arômes et les fragrances sont deux catalogues distincts, avec leurs propres règles.",
        "en": "Flavours and fragrances are two separate catalogues, each with its own rules.",
        "de": "Aromen und Düfte sind zwei getrennte Kataloge mit eigenen Regeln.",
    },
    "opt_flavor": {
        "fr": "Un arôme pour un produit alimentaire (boisson, yaourt, biscuit…)",
        "en": "A flavour for a food product (drink, yogurt, biscuit…)",
        "de": "Ein Aroma für ein Lebensmittel (Getränk, Joghurt, Keks…)",
    },
    "opt_fragrance": {
        "fr": "Une fragrance pour un produit parfumé (savon, lessive, bougie…)",
        "en": "A fragrance for a scented product (soap, detergent, candle…)",
        "de": "Ein Duft für ein parfümiertes Produkt (Seife, Waschmittel, Kerze…)",
    },
    "q_application_flavor": {
        "fr": "À quel produit fini votre arôme est-il destiné ?",
        "en": "Which finished product is your flavour for?",
        "de": "Für welches Endprodukt ist Ihr Aroma bestimmt?",
    },
    "q_application_fragrance": {
        "fr": "À quel produit fini votre fragrance est-elle destinée ?",
        "en": "Which finished product is your fragrance for?",
        "de": "Für welches Endprodukt ist Ihr Duft bestimmt?",
    },
    "why_application": {
        "fr": "Le produit fini détermine les références possibles : chacune n'est validée que pour certaines applications (fiche catalogue).",
        "en": "The finished product determines the possible references: each one is only validated for certain applications (catalogue sheet).",
        "de": "Das Endprodukt bestimmt die möglichen Referenzen: Jede ist nur für bestimmte Anwendungen freigegeben (Katalogblatt).",
    },
    "opt_other": {"fr": "Autre produit", "en": "Other product", "de": "Anderes Produkt"},
    "q_other": {"fr": "Quel est votre produit ?", "en": "What is your product?", "de": "Um welches Produkt geht es?"},
    "why_other": {
        "fr": "Ces produits finis sont couverts par le catalogue en dehors des familles principales.",
        "en": "These finished products are covered by the catalogue outside the main families.",
        "de": "Diese Endprodukte deckt der Katalog außerhalb der Hauptfamilien ab.",
    },

    # --- Profil ---
    "q_profil_flavor": {
        "fr": "Quel profil de goût voulez-vous pour votre {app} ?",
        "en": "Which taste profile would you like for your {app}?",
        "de": "Welches Geschmacksprofil wünschen Sie für Ihr Produkt ({app})?",
    },
    "q_profil_fragrance": {
        "fr": "Quelle famille olfactive pour votre {app} ?",
        "en": "Which olfactory family for your {app}?",
        "de": "Welche Duftfamilie für Ihr Produkt ({app})?",
    },
    "why_profil_suffix": {
        "fr": "Le préciser maintenant évite une version d'échantillon.",
        "en": "Specifying it now saves a sample iteration.",
        "de": "Wenn Sie es jetzt angeben, sparen Sie eine Musterrunde.",
    },
    "opt_profil_any": {
        "fr": "Je ne sais pas encore : montrez-moi les possibilités",
        "en": "Not sure yet: show me the options",
        "de": "Noch unklar: zeigen Sie mir die Möglichkeiten",
    },

    # --- Masquant ---
    "q_masquant": {
        "fr": "Votre base protéinée a-t-elle un arrière-goût à masquer (amertume, notes métalliques) ?",
        "en": "Does your protein base have an aftertaste to mask (bitterness, metallic notes)?",
        "de": "Hat Ihre Proteinbasis einen Nachgeschmack, der überdeckt werden soll (Bitterkeit, metallische Noten)?",
    },
    "why_masquant_default": {
        "fr": "Les protéines laissent souvent une amertume que l'arôme seul ne couvre pas.",
        "en": "Proteins often leave a bitterness that the flavour alone does not cover.",
        "de": "Proteine hinterlassen oft eine Bitterkeit, die das Aroma allein nicht abdeckt.",
    },
    "opt_masquant_oui": {
        "fr": "Oui : ajouter un masquant à l'échantillon",
        "en": "Yes: add a masking agent to the sample",
        "de": "Ja: dem Muster einen Maskierer hinzufügen",
    },
    "opt_masquant_non": {"fr": "Non", "en": "No", "de": "Nein"},
    "opt_masquant_any": {"fr": "Je ne sais pas encore", "en": "Not sure yet", "de": "Noch unklar"},

    # --- Procédé ---
    "q_procede_fragrance": {
        "fr": "Dans quelle base sera utilisé le parfum de votre {app} ?",
        "en": "In which base will the fragrance of your {app} be used?",
        "de": "In welcher Grundlage wird der Duft Ihres Produkts ({app}) verwendet?",
    },
    "q_procede_baked": {
        "fr": "Votre produit ({app}) est-il cuit ou chauffé ?",
        "en": "Is your product ({app}) baked or heated?",
        "de": "Wird Ihr Produkt ({app}) gebacken oder erhitzt?",
    },
    "q_procede_other": {
        "fr": "Comment votre produit ({app}) est-il fabriqué et conservé ?",
        "en": "How is your product ({app}) made and preserved?",
        "de": "Wie wird Ihr Produkt ({app}) hergestellt und haltbar gemacht?",
    },
    "why_procede_fragrance": {
        "fr": "Chaque fragrance du catalogue n'est stable que sur une plage de pH (de pH {low} à {high} selon la référence) : hors de cette plage, la note se dégrade dans le produit fini.",
        "en": "Each fragrance in the catalogue is only stable within a pH range (from pH {low} to {high} depending on the reference): outside it, the note degrades in the finished product.",
        "de": "Jeder Duft im Katalog ist nur in einem pH-Bereich stabil (je nach Referenz pH {low} bis {high}): außerhalb davon baut die Note im Endprodukt ab.",
    },
    "why_procede_flavor_suffix": {
        "fr": "La stabilité de chaque arôme (pH, chaleur, cuisson) est indiquée sur sa fiche.",
        "en": "Each flavour's stability (pH, heat, baking) is stated on its sheet.",
        "de": "Die Stabilität jedes Aromas (pH, Hitze, Backen) steht auf seinem Datenblatt.",
    },
    "opt_alcalin": {"fr": "Base alcaline, pH 9 à 11 (lessive, savon)", "en": "Alkaline base, pH 9 to 11 (detergent, soap)", "de": "Alkalische Grundlage, pH 9 bis 11 (Waschmittel, Seife)"},
    "opt_neutre": {"fr": "Base douce, pH 5 à 7 (gel douche, crème, shampooing)", "en": "Mild base, pH 5 to 7 (shower gel, cream, shampoo)", "de": "Milde Grundlage, pH 5 bis 7 (Duschgel, Creme, Shampoo)"},
    "opt_alcool_cire": {"fr": "Alcool ou cire (eau de parfum, bougie)", "en": "Alcohol or wax (eau de parfum, candle)", "de": "Alkohol oder Wachs (Eau de Parfum, Kerze)"},
    "opt_cuisson": {"fr": "Cuisson au four, 180 °C ou plus", "en": "Oven-baked, 180 °C or more", "de": "Im Ofen gebacken, 180 °C oder mehr"},
    "opt_chaleur_baked": {"fr": "Chauffé sans passer au four (pasteurisation, 90 °C)", "en": "Heated without baking (pasteurisation, 90 °C)", "de": "Erhitzt, ohne Backen (Pasteurisierung, 90 °C)"},
    "opt_chaleur": {"fr": "Traitement thermique (pasteurisation, UHT)", "en": "Heat treatment (pasteurisation, UHT)", "de": "Wärmebehandlung (Pasteurisierung, UHT)"},
    "opt_acide_laitier": {"fr": "Produit fermenté ou acidifié, pH 4 environ (yaourt)", "en": "Fermented or acidified product, around pH 4 (yogurt)", "de": "Fermentiertes oder gesäuertes Produkt, etwa pH 4 (Joghurt)"},
    "opt_acide_protein": {"fr": "Boisson acidifiée, pH 3,5 ou moins", "en": "Acidified drink, pH 3.5 or lower", "de": "Gesäuertes Getränk, pH 3,5 oder niedriger"},
    "opt_acide": {"fr": "Boisson acide, pH 3 ou moins (soda, citronnade)", "en": "Acidic drink, pH 3 or lower (soda, lemonade)", "de": "Saures Getränk, pH 3 oder niedriger (Limonade)"},
    "opt_edulcorants": {"fr": "Avec édulcorants (sucralose, stévia)", "en": "With sweeteners (sucralose, stevia)", "de": "Mit Süßstoffen (Sucralose, Stevia)"},
    "opt_procede_any": {"fr": "Aucune contrainte de fabrication particulière", "en": "No particular processing constraint", "de": "Keine besondere Verarbeitungsvorgabe"},

    # --- Allergènes ---
    "q_allergenes_fragrance": {
        "fr": "Votre produit doit-il être sans allergène parfumant à déclarer ?",
        "en": "Must your product be free of fragrance allergens to declare?",
        "de": "Muss Ihr Produkt frei von deklarationspflichtigen Duftallergenen sein?",
    },
    "q_allergenes_flavor": {
        "fr": "Votre produit doit-il être exempt d'un allergène ?",
        "en": "Must your product be free of an allergen?",
        "de": "Muss Ihr Produkt frei von einem Allergen sein?",
    },
    "why_allergenes_fragrance": {
        "fr": "{n} substances parfumantes doivent être déclarées sur l'étiquette (règlement CE 1223/2009, annexe III). Une crème pour peaux sensibles l'exige : c'était la contrainte du projet PJ-010.",
        "en": "{n} fragrance substances must be declared on the label (Regulation EC 1223/2009, Annex III). A cream for sensitive skin requires it: it was the constraint of project PJ-010.",
        "de": "{n} Duftstoffe müssen auf dem Etikett angegeben werden (Verordnung EG 1223/2009, Anhang III). Eine Creme für empfindliche Haut verlangt das: Es war die Vorgabe von Projekt PJ-010.",
    },
    "why_allergenes_flavor": {
        "fr": "{n} allergènes doivent être déclarés (règlement UE 1169/2011, annexe II). Un arôme sur support lacté rend tout le produit incompatible avec une allégation « sans lactose ».",
        "en": "{n} allergens must be declared (Regulation EU 1169/2011, Annex II). A flavour on a dairy carrier makes the whole product incompatible with a “lactose-free” claim.",
        "de": "{n} Allergene müssen angegeben werden (Verordnung EU 1169/2011, Anhang II). Ein Aroma auf Milchträger macht das ganze Produkt unvereinbar mit der Angabe „laktosefrei“.",
    },
    "opt_aucun_declare": {
        "fr": "Oui : aucun allergène parfumant à déclarer (peaux sensibles, bébé)",
        "en": "Yes: no fragrance allergen to declare (sensitive skin, baby)",
        "de": "Ja: keine deklarationspflichtigen Duftallergene (empfindliche Haut, Baby)",
    },
    "opt_allergenes_declared_ok": {
        "fr": "Non : des allergènes déclarés sur l'étiquette sont acceptés",
        "en": "No: allergens declared on the label are acceptable",
        "de": "Nein: auf dem Etikett angegebene Allergene sind akzeptabel",
    },
    "opt_sans_lait": {"fr": "Sans lait ni lactose", "en": "Milk- and lactose-free", "de": "Ohne Milch und Laktose"},
    "opt_sans_fruits_a_coque": {"fr": "Sans fruits à coque", "en": "Tree-nut-free", "de": "Ohne Schalenfrüchte"},
    "opt_sans_gluten": {"fr": "Sans gluten", "en": "Gluten-free", "de": "Glutenfrei"},
    "opt_allergenes_any": {"fr": "Pas d'exclusion d'allergène", "en": "No allergen exclusion", "de": "Kein Allergen ausgeschlossen"},

    # --- Certification ---
    "q_certification": {
        "fr": "Votre produit doit-il porter une certification ?",
        "en": "Does your product need a certification?",
        "de": "Braucht Ihr Produkt eine Zertifizierung?",
    },
    "why_certification": {
        "fr": "{n} des {total} projets de notre historique exigeaient une certification : une référence non certifiée ne peut pas être retenue, même si le goût convient.",
        "en": "{n} of the {total} projects in our history required a certification: a non-certified reference cannot be selected, even if the taste is right.",
        "de": "{n} der {total} Projekte in unserer Historie verlangten eine Zertifizierung: Eine nicht zertifizierte Referenz kommt nicht in Frage, auch wenn der Geschmack passt.",
    },
    "opt_vegan": {"fr": "Vegan", "en": "Vegan", "de": "Vegan"},
    "opt_halal": {"fr": "Halal", "en": "Halal", "de": "Halal"},
    "opt_casher": {"fr": "Casher", "en": "Kosher", "de": "Koscher"},
    "opt_bio": {"fr": "Bio", "en": "Organic", "de": "Bio"},
    "opt_ecolabel": {"fr": "Compatible Ecolabel et cosmétique bio", "en": "Ecolabel and organic cosmetics compatible", "de": "Ecolabel- und Biokosmetik-kompatibel"},
    "opt_certification_any": {"fr": "Aucune certification exigée", "en": "No certification required", "de": "Keine Zertifizierung erforderlich"},

    # --- Sucrosité ---
    "q_sucrosite_flavor": {"fr": "Quelle sucrosité perçue recherchez-vous ?", "en": "What perceived sweetness are you looking for?", "de": "Welche wahrgenommene Süße wünschen Sie?"},
    "q_sucrosite_fragrance": {"fr": "Quelle douceur pour la senteur ?", "en": "How sweet should the scent be?", "de": "Wie süß soll der Duft sein?"},
    "why_sucrosite_suffix": {
        "fr": "La sucrosité perçue de chaque référence est renseignée dans son profil sensoriel.",
        "en": "Each reference's perceived sweetness is recorded in its sensory profile.",
        "de": "Die wahrgenommene Süße jeder Referenz ist in ihrem sensorischen Profil erfasst.",
    },
    "sweet_flavor_0": {"fr": "Peu sucré, voire sans sucre", "en": "Barely sweet, or sugar-free", "de": "Kaum süß oder zuckerfrei"},
    "sweet_flavor_50": {"fr": "Modérément sucré", "en": "Moderately sweet", "de": "Mäßig süß"},
    "sweet_flavor_100": {"fr": "Sucré, gourmand", "en": "Sweet, indulgent", "de": "Süß, genussvoll"},
    "sweet_fragrance_0": {"fr": "Sèche, sans note sucrée", "en": "Dry, no sweet note", "de": "Trocken, ohne süße Note"},
    "sweet_fragrance_50": {"fr": "Légèrement douce", "en": "Slightly soft", "de": "Leicht weich"},
    "sweet_fragrance_100": {"fr": "Douce et sucrée (miel, vanille)", "en": "Soft and sweet (honey, vanilla)", "de": "Weich und süß (Honig, Vanille)"},

    # --- Intensité ---
    "q_intensite_flavor": {"fr": "Quelle intensité de goût recherchez-vous ?", "en": "What taste intensity are you looking for?", "de": "Welche Geschmacksintensität wünschen Sie?"},
    "q_intensite_fragrance": {"fr": "Quelle tenue recherchez-vous ?", "en": "What longevity are you looking for?", "de": "Welche Haftung wünschen Sie?"},
    "why_intensite_suffix": {
        "fr": "L'intensité est mesurée au dosage recommandé de chaque fiche.",
        "en": "Intensity is measured at each sheet's recommended dosage.",
        "de": "Die Intensität wird bei der empfohlenen Dosierung jedes Datenblatts gemessen.",
    },
    "int_flavor_faible": {"fr": "Légère, en arrière-plan", "en": "Light, in the background", "de": "Leicht, im Hintergrund"},
    "int_flavor_moyenne": {"fr": "Équilibrée", "en": "Balanced", "de": "Ausgewogen"},
    "int_flavor_forte": {"fr": "Intense, goût marqué", "en": "Intense, pronounced taste", "de": "Intensiv, ausgeprägter Geschmack"},
    "int_fragrance_faible": {"fr": "Discrète (soin délicat, peau sensible)", "en": "Subtle (delicate care, sensitive skin)", "de": "Dezent (sanfte Pflege, empfindliche Haut)"},
    "int_fragrance_moyenne": {"fr": "Équilibrée", "en": "Balanced", "de": "Ausgewogen"},
    "int_fragrance_forte": {"fr": "Longue tenue (lessive, linge sec, bougie)", "en": "Long-lasting (detergent, dry laundry, candle)", "de": "Langanhaltend (Waschmittel, trockene Wäsche, Kerze)"},
    "opt_any": {"fr": "Peu importe", "en": "No preference", "de": "Egal"},

    # --- Naturalité ---
    "q_naturalite_flavor": {"fr": "Quelle mention d'origine voulez-vous sur l'étiquette ?", "en": "Which origin claim do you want on the label?", "de": "Welche Herkunftsangabe wünschen Sie auf dem Etikett?"},
    "q_naturalite_fragrance": {"fr": "Quelle part d'ingrédients d'origine naturelle au minimum ?", "en": "What minimum share of ingredients of natural origin?", "de": "Welcher Mindestanteil an Inhaltsstoffen natürlichen Ursprungs?"},
    "why_naturalite_fragrance": {
        "fr": "La part d'origine naturelle des fragrances du catalogue va de {low} % à {high} %. Elle conditionne une allégation « naturel » ou un label.",
        "en": "The share of natural origin of the catalogue's fragrances ranges from {low}% to {high}%. It determines whether a “natural” claim or a label is possible.",
        "de": "Der Anteil natürlichen Ursprungs der Düfte im Katalog reicht von {low} % bis {high} %. Davon hängt eine Angabe „natürlich“ oder ein Label ab.",
    },
    "why_naturalite_flavor": {
        "fr": "La mention d'étiquette en dépend : « 100 % naturel » exige que tout l'arôme vienne de la source nommée, « naturel » accepte d'autres sources naturelles (FAQ naturalité).",
        "en": "The label claim depends on it: “100% natural” requires the whole flavour to come from the named source, “natural” accepts other natural sources (naturalness FAQ).",
        "de": "Davon hängt die Etikettangabe ab: „100 % natürlich“ verlangt, dass das ganze Aroma aus der genannten Quelle stammt, „natürlich“ lässt andere natürliche Quellen zu (FAQ Natürlichkeit).",
    },
    "opt_nat_50": {"fr": "Au moins 50 % d'origine naturelle", "en": "At least 50% of natural origin", "de": "Mindestens 50 % natürlichen Ursprungs"},
    "opt_nat_25": {"fr": "Au moins 25 % d'origine naturelle", "en": "At least 25% of natural origin", "de": "Mindestens 25 % natürlichen Ursprungs"},
    "opt_nat_100": {"fr": "« Arôme 100 % naturel » sur l'étiquette", "en": "“100% natural flavour” on the label", "de": "„100 % natürliches Aroma“ auf dem Etikett"},
    "opt_nat_naturel": {"fr": "« Arôme naturel » sur l'étiquette", "en": "“Natural flavour” on the label", "de": "„Natürliches Aroma“ auf dem Etikett"},
    "opt_nat_any_flavor": {"fr": "Peu importe (molécules nature-identiques acceptées)", "en": "No preference (nature-identical molecules accepted)", "de": "Egal (naturidentische Moleküle zulässig)"},

    # --- Marché ---
    "q_marche": {"fr": "Dans quel pays lancerez-vous votre produit en premier ?", "en": "In which country will you launch your product first?", "de": "In welchem Land bringen Sie Ihr Produkt zuerst auf den Markt?"},
    "why_marche": {"fr": "Chaque référence n'est autorisée que sur certains marchés.", "en": "Each reference is only authorised in certain markets.", "de": "Jede Referenz ist nur auf bestimmten Märkten zugelassen."},
    "opt_marche_any": {"fr": "Pas encore décidé", "en": "Not decided yet", "de": "Noch nicht entschieden"},

    # --- Résultat ---
    "answer_profil": {"fr": "Profil {family}", "en": "{family} profile", "de": "Profil {family}"},
    "check_application": {"fr": "prévu pour {apps}", "en": "intended for {apps}", "de": "vorgesehen für {apps}"},
    "check_intensite": {"fr": "intensité {level}", "en": "{level} intensity", "de": "Intensität {level}"},
    "check_sucrosite": {"fr": "sucrosité : {level}", "en": "sweetness: {level}", "de": "Süße: {level}"},
    "check_marche": {"fr": "autorisé : {markets}", "en": "authorised: {markets}", "de": "zugelassen: {markets}"},
    "warn_restricted": {"fr": "Diffusion restreinte : {detail}.", "en": "Restricted distribution: {detail}.", "de": "Eingeschränkter Vertrieb: {detail}."},
    "warn_development": {"fr": "En développement : échantillon possible, pas encore commandable.", "en": "In development: sample possible, not yet orderable.", "de": "In Entwicklung: Muster möglich, noch nicht bestellbar."},
    "warn_fragrance_allergens": {"fr": "Allergènes à déclarer sur l'étiquette : {allergens}.", "en": "Allergens to declare on the label: {allergens}.", "de": "Auf dem Etikett anzugebende Allergene: {allergens}."},
    "warn_food_allergen": {"fr": "Allergène à déclarer : {allergens}.", "en": "Allergen to declare: {allergens}.", "de": "Anzugebendes Allergen: {allergens}."},
    "expl_head": {"fr": "{name} ({reference}) : {profile}.", "en": "{name} ({reference}): {profile}.", "de": "{name} ({reference}): {profile}."},
    "expl_criteria": {"fr": "Répond à vos critères : {criteria}.", "en": "Meets your criteria: {criteria}.", "de": "Erfüllt Ihre Kriterien: {criteria}."},
    "expl_terms": {
        "fr": "Dosage conseillé : {dosage} ; fabrication en {days} jours ouvrés, à partir de {moq} kg ({price} €/kg).",
        "en": "Recommended dosage: {dosage}; made in {days} working days, from {moq} kg (€{price}/kg).",
        "de": "Empfohlene Dosierung: {dosage}; Herstellung in {days} Werktagen, ab {moq} kg ({price} €/kg).",
    },
    "summary_one": {"fr": "1 référence sur {total} répond à votre brief.", "en": "1 of {total} references matches your brief.", "de": "1 von {total} Referenzen passt zu Ihrem Briefing."},
    "summary_many": {"fr": "{n} références sur {total} répondent à votre brief.", "en": "{n} of {total} references match your brief.", "de": "{n} von {total} Referenzen passen zu Ihrem Briefing."},
    "qualif_covered": {
        "fr": "Les critères à l'origine de {n} des {total} retouches d'échantillons observées dans nos projets sont vérifiés pour cette recommandation.",
        "en": "The criteria behind {n} of the {total} sample reworks seen in our projects are checked for this recommendation.",
        "de": "Die Kriterien hinter {n} der {total} Musterüberarbeitungen in unseren Projekten sind für diese Empfehlung geprüft.",
    },
    "qualif_none": {
        "fr": "Votre brief ne précise encore aucune des causes de retouche fréquentes.",
        "en": "Your brief does not yet cover any of the frequent rework causes.",
        "de": "Ihr Briefing deckt noch keine der häufigen Überarbeitungsursachen ab.",
    },
    "sample_ok": {
        "fr": "Brief qualifié : un échantillon de 1 à 2 kg de la référence choisie suffit pour valider.",
        "en": "Qualified brief: a 1 to 2 kg sample of the chosen reference is enough to validate.",
        "de": "Qualifiziertes Briefing: Ein Muster von 1 bis 2 kg der gewählten Referenz reicht zur Freigabe.",
    },
    "sample_todo": {
        "fr": "Avant de commander un échantillon, précisez le profil et le procédé de fabrication : ce sont les deux premières causes de retouche dans nos projets.",
        "en": "Before ordering a sample, specify the profile and the manufacturing process: they are the two main causes of rework in our projects.",
        "de": "Geben Sie vor der Musterbestellung Profil und Herstellungsverfahren an: Das sind die zwei häufigsten Überarbeitungsursachen in unseren Projekten.",
    },
    "sample_policy": {
        "fr": "Échantillon gratuit jusqu'à 2 kg par version ; versions V1 à V3 incluses, 350 € par version à partir de la V4.",
        "en": "Free sample up to 2 kg per version; versions V1 to V3 included, €350 per version from V4.",
        "de": "Kostenloses Muster bis 2 kg pro Version; Versionen V1 bis V3 inklusive, 350 € pro Version ab V4.",
    },
    "complement": {
        "fr": "À associer à l'arôme choisi : {profile} (dosage {dosage}).",
        "en": "To combine with the chosen flavour: {profile} (dosage {dosage}).",
        "de": "Mit dem gewählten Aroma kombinieren: {profile} (Dosierung {dosage}).",
    },
    "alt_text": {
        "fr": "Sans le critère « {criterion} », {name} ({reference}) conviendrait.",
        "en": "Without the “{criterion}” criterion, {name} ({reference}) would fit.",
        "de": "Ohne das Kriterium „{criterion}“ würde {name} ({reference}) passen.",
    },
    "expert_no_product": {
        "fr": "Aucune référence du catalogue n'est prévue pour ce produit.",
        "en": "No catalogue reference is intended for this product.",
        "de": "Keine Katalogreferenz ist für dieses Produkt vorgesehen.",
    },
    "expert_summary": {
        "fr": "Aucune référence ne réunit tous vos critères ({criteria}).",
        "en": "No reference meets all your criteria ({criteria}).",
        "de": "Keine Referenz erfüllt alle Ihre Kriterien ({criteria}).",
    },
    "expert_message": {
        "fr": "Un expert Givaudan peut étudier une création sur mesure : votre brief et vos réponses lui sont transmis, sans échantillon commandé à l'aveugle.",
        "en": "A Givaudan expert can study a tailor-made creation: your brief and answers are passed on to them, with no sample ordered blindly.",
        "de": "Ein Givaudan-Experte kann eine maßgeschneiderte Kreation prüfen: Ihr Briefing und Ihre Antworten werden weitergeleitet, ohne blind ein Muster zu bestellen.",
    },
}

# Formulation naturelle de certaines familles de l'application dans une phrase.
APP_WORDING = {
    "Lessive ou entretien": {"fr": "lessive ou produit d'entretien", "en": "detergent or household product",
                             "de": "Waschmittel oder Haushaltsprodukt"},
}


def t(lang: str, key: str, **values) -> str:
    text = TEXTS[key].get(lang) or TEXTS[key]["fr"]
    return text.format(**values) if values else text


def quote(lang: str, text: str) -> str:
    start, end = QUOTES.get(lang, QUOTES["fr"])
    return f"{start}{text}{end}"


@lru_cache(maxsize=1)
def catalogue() -> dict:
    return json.loads(CATALOGUE_PATH.read_text(encoding="utf-8"))


def catalogue_text(lang: str, kind: str, value: str) -> str:
    """Un texte du catalogue (famille, application, pays…) dans la langue demandée."""
    if lang == "fr" or value is None:
        return value
    entry = catalogue().get(kind, {}).get(value)
    return entry[lang] if entry else value


def product_text(lang: str, field: str, product: dict) -> str:
    """Champ d'une fiche (profil, stabilité…) traduit ; les listes sont traduites élément par élément."""
    value = product[field]
    if lang == "fr":
        return value
    if field in ("profile", "stability"):
        return catalogue()[field][product["product_id"]][lang]
    if field == "applications":
        return ", ".join(catalogue_text(lang, "application", a.strip()) for a in value.split(","))
    if field == "markets":
        return ", ".join(catalogue_text(lang, "country", m.strip()) for m in value.split(","))
    if field == "certifications":
        whole = catalogue()["certifications"].get(value)
        if whole:
            return whole[lang]
        return ", ".join(catalogue_text(lang, "certifications", c.strip()) for c in value.split(","))
    if field == "allergens":
        whole = catalogue()["allergens"].get(value)
        if whole:
            return whole[lang]
        return ", ".join(catalogue_text(lang, "allergens", a.strip()) for a in value.split(","))
    if field == "intensity":
        return catalogue_text(lang, "intensity", value)
    if field == "naturalness":
        match = re.match(r"(\d+) % d'origine naturelle", value)
        if match:
            return catalogue()["naturalness"]["pattern_percent"][lang].format(pct=match.group(1))
        return catalogue_text(lang, "naturalness", value)
    if field == "status":
        return catalogue_text(lang, "status", value)
    if field == "dosage":
        text = value.replace(" à ", " to " if lang == "en" else " bis ")
        text = text.replace("en parfum fin", "in fine fragrance" if lang == "en" else "im Feinparfüm")
        if lang == "en":
            text = re.sub(r"(\d),(\d)", r"\1.\2", text).replace(" %", "%")
        return text
    if field == "family":
        return catalogue_text(lang, "family", value)
    return value
