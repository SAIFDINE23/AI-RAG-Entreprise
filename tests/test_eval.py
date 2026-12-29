"""Le barème automatique du jeu de test."""
import sys
from pathlib import Path

import pytest
from langchain_core.documents import Document

sys.path.append(str(Path(__file__).resolve().parent.parent / "eval"))

import run_eval  # noqa: E402

CHECK = {"attendu": [r"\b1650\b"], "interdit": [r"\b1600\b"]}


@pytest.mark.parametrize("answer, verdict", [
    ("La superficie est de 1 650 m² [1].", "juste"),
    ("La superficie est de 1 650 m².", "juste"),
    ("La superficie est de 1 600 m².", "faux"),
    ("1 650 m² ou 1 600 m² selon les extraits.", "à relire"),
    ("Le contexte ne mentionne aucune valeur.", "refus à tort"),
])
def test_verdict(answer, verdict):
    assert run_eval.classify(answer, CHECK, "piege") == verdict


def test_hors_corpus():
    assert run_eval.classify("Le contexte ne précise pas ce montant.", {}, "hors_corpus") == "juste"
    assert run_eval.classify("L'amende est de 1 500 euros.", {}, "hors_corpus") == "inventé"


def test_rang_du_bon_extrait():
    chunks = [Document(page_content=t, metadata={"source": s, "page": 11}) for s, t in
              [("autre.pdf", "6 000 mètres carrés"), ("a.pdf", "rien"), ("a.pdf", "6 000 mètres\ncarrés")]]
    proof = {"document": "a.pdf", "pages": [12], "phrase": "6 000 mètres carrés"}
    assert run_eval.retrieval_scores(chunks, [proof]) == [3]
    assert run_eval.retrieval_scores(chunks[:2], [proof]) == [None]


def test_ragas_retire_les_renvois_avant_de_juger():
    import ragas_eval
    assert ragas_eval.clean_answer("Une cellule fait 6 000 m² [1]. Voir aussi [2][3].") == "Une cellule fait 6 000 m². Voir aussi."


def test_ragas_moyennes_et_pertinence_hors_refus():
    import ragas_eval
    questions = [
        {"id": "Q1", "type": "simple", "verdict": "juste", "contextes": ["x"]},
        {"id": "Q2", "type": "simple", "verdict": "refus à tort", "contextes": ["x"]},
        {"id": "Q3", "type": "simple", "verdict": "juste", "contextes": ["x"]},  # pas encore notée
    ]
    scores = [(questions[0], {"faithfulness": 1.0, "answer_relevancy": 0.8}),
              (questions[1], {"faithfulness": 0.5, "answer_relevancy": 0.0})]
    summary = ragas_eval.merge_scores(questions, scores)
    assert summary["fidelite"] == pytest.approx(0.75)
    assert summary["pertinence"] == pytest.approx(0.4)
    assert summary["pertinence_hors_refus"] == pytest.approx(0.8)
    assert summary["fidelite_n"] == 2 and "ragas" not in questions[2]


def test_ragas_ignore_un_score_manquant():
    import ragas_eval
    questions = [{"id": "Q1", "type": "simple", "verdict": "juste", "contextes": ["x"]},
                 {"id": "Q2", "type": "simple", "verdict": "juste", "contextes": ["x"]}]
    scores = [(questions[0], {"faithfulness": None, "answer_relevancy": 0.6}),
              (questions[1], {"faithfulness": 0.9, "answer_relevancy": 0.4})]
    assert ragas_eval.merge_scores(questions, scores)["fidelite"] == pytest.approx(0.9)


def test_ragas_reprise_garde_les_notes_deja_obtenues():
    import ragas_eval
    record = {"id": "Q1", "type": "simple", "verdict": "juste",
              "ragas": {"faithfulness": 0.9, "answer_relevancy": None}}
    assert ragas_eval.missing(record)
    summary = ragas_eval.merge_scores([record], [(record, {"faithfulness": None, "answer_relevancy": 0.7})])
    assert record["ragas"] == {"faithfulness": 0.9, "answer_relevancy": 0.7}
    assert not ragas_eval.missing(record) and summary["pertinence_n"] == 1


def test_ragas_compte_les_notes_manquantes():
    import ragas_eval
    questions = [{"id": "Q1", "type": "simple", "verdict": "juste", "contextes": ["x"]},
                 {"id": "Q2", "type": "simple", "verdict": "juste", "contextes": ["x"]}]
    summary = ragas_eval.merge_scores(questions, [(questions[0], {"faithfulness": 1.0, "answer_relevancy": None})])
    assert (summary["fidelite_n"], summary["pertinence_n"], summary["questions_a_noter"]) == (1, 0, 2)
    assert summary["pertinence"] is None
