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
