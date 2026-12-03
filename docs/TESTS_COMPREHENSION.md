# Tests de compréhension et de pertinence de l'agent

Équipe 10. Ces tests portent sur l'agent de qualification du brief (`agent.py`) et sur le chatbot (`/ask`, `/search`). Rapport d'équipe du 3 décembre, corrigé le même jour.

**Les tests sont automatisés** dans [`tests/test_comprehension.py`](../tests/test_comprehension.py) et relancés à chaque push par la CI.

## Protocole
- **Agent** : `POST /agent/next` avec `{"brief": "<la demande>"}`. À chaque question posée, on répond `peu_importe` : on mesure ainsi ce que l'agent comprend du brief seul.
- **Chatbot** : `POST /search` ou `POST /ask`. On relève les premières sources (métadonnée `reference`). Le mode léger (`LIGHT_MODE=1`) suffit. La version complète a aussi été vérifiée.
- **Référence** : `data/raw/products.csv` (référence, famille, applications, allergènes, certifications).

## Résultats après correctifs

| Test | Demande | Attendu | Agent | Chatbot |
|---|---|---|---|---|
| 1 | « Je cherche un arôme fruité pour une boisson protéinée pasteurisée, avec un masquant pour l'arrière-goût de protéine » | Boisson protéinée, Fruité, chaleur, masquant oui ; FLV-201 + FLV-214 ; brief qualifié | ✅ aucune question reposée | ✅ FLV-201, FLV-214 |
| 2a | « … un goût de fruit qui cache le goût de la protéine ; la boisson est pasteurisée » | comme le test 1 | ✅ | ✅ FLV-201, FLV-214 |
| 2b | « A fruity flavour for a pasteurised protein shake, masking the protein aftertaste » | comme le test 1 | ✅ | ✅ FLV-201 en tête ; FLV-214 en version complète |
| 3 | « Je cherche un arôme pour des chips au barbecue » | chips, Salé ; FLV-216 | ✅ | ✅ FLV-216 |
| 4 | « Je cherche un parfum coco pour une crème solaire » | FRG-112 Coco Monoï | ✅ | ✅ FRG-112 |
| 5 | « Je cherche un arôme vanille pour un yaourt bio sans lactose » | expert ; FLV-203 jamais proposé (lait, pas bio) | ✅ expert + alternative FLV-208 | ✅ FLV-208 en tête, FLV-203 jamais en tête |
| 6a | « Je cherche une fragrance fraîche pour une lessive » | au moins une de FRG-105, FRG-106, FRG-114 | ✅ la question du profil est posée, puis les senteurs fraîches passent en premier | ✅ FRG-105, FRG-114, FRG-106 |
| 6b | « Je cherche une fragrance propre pour une lessive » | FRG-105 | ✅ | ✅ FRG-105 |

## Erreurs trouvées, et correctifs
1. **« fraîche » pour une lessive menait à un expert à tort.** La famille « Frais » n'a aucune fragrance de lessive. Une préférence lue dans le brief n'est maintenant gardée que si elle existe pour ce produit fini. Sinon, la question est posée, et les références à la senteur fraîche (profil sensoriel `fraicheur_chaleur` = 0) passent en premier.
2. **Le chatbot ne retrouvait pas le masquant sans le mot « masquant ».** Deux corrections :
   - le masquant est compris dans les trois langues (« cache le goût de la protéine », « masking », « Nachgeschmack ») ;
   - il remonte dans les sources quand le brief le demande.
3. **Les questions déjà répondues dans le brief étaient reposées.** Les règles de lecture du brief sont livrées à l'application (`brief_cues`, pack 1.2 et suivants).
4. **La question du masquant n'acceptait pas « peu importe ».** L'option « Je ne sais pas encore » a été ajoutée.
5. Côté application (dépôt `hackathon-app`), le choix « Autre » au produit fini sautait la question du produit précis. La correction est à faire dans l'application.

## Recherche V2.4 (pour ces tests)
- **Fiches ajoutées aux candidats** : les fiches que le catalogue désigne pour le produit fini et le profil cités sont examinées même si la similarité ne les avait pas retenues. Cela compte pour un brief en anglais ou en allemand et pour le mode léger.
- **Masquant** : il remonte quand le brief le demande.
- **Contraintes** : une fiche qui ne tient pas une contrainte explicite (allergène, certification) ne passe jamais en tête, s'il existe une alternative conforme pour ce produit fini. Sinon, l'application signale la non-conformité et propose l'expert (parcours de démo de Marc).
- **Mesure** : évaluation inchangée sur les 30 + 10 cas (MRR 1,000). Le mode léger passe de 0,917 à 0,940.

## Limite connue
En mode léger (recherche par mots, sans IA), un brief en anglais retrouve l'arôme principal mais pas toujours le masquant. La version complète le retrouve.
