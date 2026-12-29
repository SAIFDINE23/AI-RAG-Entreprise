"""Mesure la fidélité et la pertinence des réponses avec RAGAS, à partir d'une mesure de run_eval.py.

    python eval/ragas_eval.py --nom hybride-rerank          # lit eval/results/hybride-rerank.json

- fidélité (faithfulness) : part des affirmations de la réponse que les extraits transmis soutiennent.
- pertinence (answer relevancy) : la réponse parle-t-elle de la question posée ? (1 = oui, 0 = évasive)

Aucune réponse de référence n'est nécessaire. Le juge est un autre modèle que celui qui répond.
Les scores sont ajoutés à eval/results/NOM.json et NOM.md.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT))

from dotenv import load_dotenv  # noqa: E402

JUDGE_MODEL = "qwen/qwen3.8-27b"  # autre famille que le modèle qui répond (gpt-oss-120b)
CITATION = re.compile(r"\s*\[\d+\]")
EVAL = ROOT / "eval"


def clean_answer(answer: str) -> str:
    """Retire les renvois [1], [2] : ils ne sont pas des affirmations."""
    return CITATION.sub("", answer).strip()


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def missing(record):
    """Vrai si une des deux notes manque (le juge a échoué : limite de débit, réponse illisible)."""
    scores = record.get("ragas") or {}
    return scores.get("faithfulness") is None or scores.get("answer_relevancy") is None


def merge_scores(questions, scores):
    """Ajoute les nouvelles notes sans écraser celles déjà obtenues ; renvoie les moyennes.

    « *_n » dit sur combien de questions chaque moyenne repose : une moyenne sur 7 questions
    sur 18 ne doit pas passer pour une moyenne sur 18.
    """
    for record, new in scores:
        old = record.get("ragas") or {}
        record["ragas"] = {k: new[k] if new[k] is not None else old.get(k) for k in new}
    answered = [r for r in questions if "ragas" in r]
    kept = [r for r in answered if r["verdict"] not in ("refus à tort",)]
    count = lambda key, rows: sum(r["ragas"][key] is not None for r in rows)  # noqa: E731
    return {
        "fidelite": mean(r["ragas"]["faithfulness"] for r in answered),
        "fidelite_n": count("faithfulness", answered),
        "pertinence": mean(r["ragas"]["answer_relevancy"] for r in answered),
        "pertinence_n": count("answer_relevancy", answered),
        "pertinence_hors_refus": mean(r["ragas"]["answer_relevancy"] for r in kept),
        "questions_a_noter": len([r for r in questions if r["type"] != "hors_corpus" and r.get("contextes")]),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--nom", required=True, help="nom d'une mesure de run_eval.py faite avec les réponses")
    parser.add_argument("--juge", default=JUDGE_MODEL)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")

    from langchain_groq import ChatGroq
    from ragas import EvaluationDataset, SingleTurnSample, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness, ResponseRelevancy
    from ragas.run_config import RunConfig

    import api
    from run_eval import CachedEmbeddings

    path = EVAL / "results" / f"{args.nom}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    questions = data["questions"]
    candidates = [r for r in questions if r["type"] != "hors_corpus" and r.get("contextes")]
    if not candidates:
        sys.exit("Aucune réponse avec extraits dans cette mesure : relance run_eval.py sans --sans-reponses.")
    todo = [r for r in candidates if missing(r)]  # relancer ne refait que ce qui a échoué
    print(f"{len(todo)} question(s) à noter sur {len(candidates)}", flush=True)

    # Groq refuse n > 1 : bypass_n fait trois appels séparés pour les trois questions de la pertinence.
    judge = LangchainLLMWrapper(ChatGroq(model=args.juge, temperature=0, max_retries=6), bypass_n=True)
    embeddings = LangchainEmbeddingsWrapper(CachedEmbeddings(api.EMBEDDING_MODEL))
    samples = [SingleTurnSample(user_input=r["question"], response=clean_answer(r["reponse"]),
                                retrieved_contexts=r["contextes"]) for r in todo]
    rows = []
    if samples:
        result = evaluate(
            EvaluationDataset(samples=samples),
            metrics=[Faithfulness(), ResponseRelevancy()],
            llm=judge, embeddings=embeddings,
            run_config=RunConfig(timeout=300, max_retries=10, max_wait=90, max_workers=1),
            raise_exceptions=False,
        )
        rows = result.to_pandas().to_dict("records")
    scores = []
    for record, row in zip(todo, rows):
        scores.append((record, {k: (None if row.get(k) != row.get(k) else round(float(row[k]), 3))
                                for k in ("faithfulness", "answer_relevancy")}))
    summary = merge_scores(questions, scores)
    summary["juge"] = args.juge
    data["ragas"] = summary
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    md = path.with_suffix(".md")
    text = md.read_text(encoding="utf-8") if md.exists() else ""
    text = text.split("\n## RAGAS")[0].rstrip("\n") + "\n"
    lines = ["", "## RAGAS", "",
             f"Juge : {args.juge}. Notes obtenues : fidélité {summary['fidelite_n']}/{summary['questions_a_noter']}, "
             f"pertinence {summary['pertinence_n']}/{summary['questions_a_noter']} questions.", "",
             "| Mesure | Valeur |", "|---|---|"]
    for key in ("fidelite", "pertinence", "pertinence_hors_refus"):
        lines.append(f"| {key} | {'—' if summary[key] is None else format(summary[key], '.0%')} |")
    lines += ["", "| Question | Fidélité | Pertinence | Verdict |", "|---|---|---|---|"]
    for r in [r for r in candidates if "ragas" in r]:
        s = r["ragas"]
        show = lambda v: "—" if v is None else f"{v:.2f}"  # noqa: E731
        lines.append(f"| {r['id']} | {show(s['faithfulness'])} | {show(s['answer_relevancy'])} | {r['verdict']} |")
    md.write_text(text + "\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
