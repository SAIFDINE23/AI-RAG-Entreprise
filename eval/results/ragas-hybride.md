# Mesure « ragas-hybride »

21 questions, 3 documents.

| Mesure | Valeur |
|---|---|
| recherche | hybride |
| rerank | non |
| extraits_transmis | 4 |
| rappel@4 | 64% |
| rappel@5 | 69% |
| rappel@20 | 94% |
| mrr | 0.61 |
| precision_document | 81% |
| latence_recherche_p95_s | 0.233 |
| reponses_justes | 61% |
| refus_a_tort | 17% |
| reponses_inventees_hors_corpus | 0% |
| latence_p95_s | 12.89 |

| Question | Type | Rang des preuves (— : absent des 20) | Verdict |
|---|---|---|---|
| Q01 | simple | 1 | juste |
| Q02 | simple | 2, 1 | juste |
| Q03 | simple | 1 | juste |
| Q04 | simple | 1 | juste |
| Q05 | simple | 1 | juste |
| Q06 | simple | 12 | à relire |
| Q07 | simple | 2 | juste |
| Q08 | piege | 2 | juste |
| Q09 | piege | 5 | à relire |
| Q10 | piege | 6 | faux |
| Q11 | piege | 1 | juste |
| Q12 | piege | 1 | juste |
| Q13 | piege | 1 | juste |
| Q14 | comparaison | 1, 6 | partiel |
| Q15 | comparaison | 1, 2 | juste |
| Q16 | tableau | 10 | refus à tort |
| Q17 | tableau | — | refus à tort |
| Q18 | tableau | 13 | refus à tort |
| Q19 | hors_corpus | sans objet | juste |
| Q20 | hors_corpus | sans objet | juste |
| Q21 | hors_corpus | sans objet | juste |

## RAGAS

Juge : qwen/qwen3.8-27b. Notes obtenues : fidélité 14/18, pertinence 15/18 questions.

| Mesure | Valeur |
|---|---|
| fidelite | 94% |
| pertinence | 71% |
| pertinence_hors_refus | 75% |

| Question | Fidélité | Pertinence | Verdict |
|---|---|---|---|
| Q01 | 1.00 | 0.81 | juste |
| Q02 | 1.00 | 0.82 | juste |
| Q03 | 1.00 | 0.82 | juste |
| Q04 | 1.00 | 0.89 | juste |
| Q05 | 1.00 | 0.84 | juste |
| Q06 | 1.00 | 0.00 | à relire |
| Q07 | 1.00 | 0.81 | juste |
| Q08 | — | — | juste |
| Q09 | — | — | à relire |
| Q10 | — | — | faux |
| Q11 | — | 0.88 | juste |
| Q12 | 1.00 | 0.78 | juste |
| Q13 | 0.50 | 0.81 | juste |
| Q14 | 0.67 | 0.84 | partiel |
| Q15 | 1.00 | 0.68 | juste |
| Q16 | 1.00 | 0.83 | refus à tort |
| Q17 | 1.00 | 0.84 | refus à tort |
| Q18 | 1.00 | 0.00 | refus à tort |
