# Mesure « ragas-hybride-rerank »

21 questions, 3 documents.

| Mesure | Valeur |
|---|---|
| recherche | hybride |
| rerank | oui |
| extraits_transmis | 4 |
| rappel@4 | 89% |
| rappel@5 | 94% |
| rappel@20 | 94% |
| mrr | 0.62 |
| precision_document | 76% |
| latence_recherche_p95_s | 4.921 |
| reponses_justes | 83% |
| refus_a_tort | 6% |
| reponses_inventees_hors_corpus | 0% |
| latence_p95_s | 23.62 |

| Question | Type | Rang des preuves (— : absent des 20) | Verdict |
|---|---|---|---|
| Q01 | simple | 2 | juste |
| Q02 | simple | 1, 1 | juste |
| Q03 | simple | 1 | juste |
| Q04 | simple | 3 | juste |
| Q05 | simple | 1 | juste |
| Q06 | simple | 2 | juste |
| Q07 | simple | 1 | juste |
| Q08 | piege | 5 | faux |
| Q09 | piege | 2 | juste |
| Q10 | piege | 3 | juste |
| Q11 | piege | 3 | juste |
| Q12 | piege | 1 | juste |
| Q13 | piege | 1 | faux |
| Q14 | comparaison | 1, 3 | juste |
| Q15 | comparaison | 1, 2 | juste |
| Q16 | tableau | 4 | juste |
| Q17 | tableau | — | refus à tort |
| Q18 | tableau | 4 | juste |
| Q19 | hors_corpus | sans objet | juste |
| Q20 | hors_corpus | sans objet | juste |
| Q21 | hors_corpus | sans objet | juste |

## RAGAS

Juge : qwen/qwen3.8-27b. Notes obtenues : fidélité 8/18, pertinence 10/18 questions.

| Mesure | Valeur |
|---|---|
| fidelite | 100% |
| pertinence | 84% |
| pertinence_hors_refus | 84% |

| Question | Fidélité | Pertinence | Verdict |
|---|---|---|---|
| Q01 | 1.00 | 0.87 | juste |
| Q02 | 1.00 | 0.83 | juste |
| Q03 | 1.00 | 0.91 | juste |
| Q04 | 1.00 | 0.90 | juste |
| Q05 | 1.00 | 0.85 | juste |
| Q06 | 1.00 | 0.86 | juste |
| Q07 | 1.00 | 0.80 | juste |
| Q08 | — | — | faux |
| Q09 | — | — | juste |
| Q10 | — | — | juste |
| Q11 | — | — | juste |
| Q12 | — | — | juste |
| Q13 | — | — | faux |
| Q14 | — | 0.84 | juste |
| Q15 | 1.00 | 0.70 | juste |
| Q16 | — | — | juste |
| Q17 | — | — | refus à tort |
| Q18 | — | 0.80 | juste |
