"""Recherche par mots exacts et fusion avec la recherche vectorielle."""
import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding

import documents
import reranker
import retrieval


def make_store(tmp_path, texts):
    store = documents.open_store(str(tmp_path), DeterministicFakeEmbedding(size=16))
    for i, text in enumerate(texts):
        store.add_documents([Document(page_content=text, metadata={"chunk_id": f"c{i}", "source": "a.pdf"})], ids=[f"c{i}"])
    return store


TEXTS = ["Chrome et ses composés : 50 µg/l", "Les entrepôts couverts", "Cantons de 1 650 mètres carrés", "Rien à voir"]


def ids(chunks):
    return [c.metadata["chunk_id"] for c in chunks]


def test_decoupage_en_mots_francais():
    assert retrieval.tokenize("L'entrepôt et les Entrepôts : 1 650 m²") == ["entrepot", "entrepot", "1650", "m2"]


def test_bm25_trouve_le_mot_exact(tmp_path):
    store = make_store(tmp_path, TEXTS)
    assert ids(retrieval.search(store, "valeur limite du chrome", 3, "bm25")) == ["c0"]
    assert ids(retrieval.search(store, "un entrepôt", 3, "bm25")) == ["c1"]
    assert retrieval.search(store, "bicyclette", 3, "bm25") == []


def test_index_bm25_suit_les_ajouts_et_suppressions(tmp_path):
    store = make_store(tmp_path, TEXTS)
    assert retrieval.search(store, "mezzanine", 3, "bm25") == []
    store.add_documents([Document(page_content="Stockage en mezzanine interdit", metadata={"chunk_id": "m"})], ids=["m"])
    assert ids(retrieval.search(store, "mezzanine", 3, "bm25")) == ["m"]
    store.delete(ids=["m"])
    assert retrieval.search(store, "mezzanine", 3, "bm25") == []


def test_fusion_favorise_un_extrait_bien_classe_des_deux_cotes():
    chunk = {n: Document(page_content=n, metadata={"chunk_id": n}) for n in "abcd"}
    fused = retrieval.fuse([[chunk["a"], chunk["b"], chunk["c"]], [chunk["d"], chunk["b"]]], 3)
    assert ids(fused)[0] == "b" and len(fused) == 3


def test_recherche_hybride_inclut_le_mot_exact(tmp_path):
    store = make_store(tmp_path, TEXTS)
    assert "c0" in ids(retrieval.search(store, "chrome", 2))


def test_reclassement_relit_tous_les_candidats_et_les_reordonne(tmp_path, monkeypatch):
    store = make_store(tmp_path, TEXTS)
    seen = []

    def fake_score(question, texts):
        seen.extend(texts)
        return [1.0 if "Rien" in t else 0.0 for t in texts]

    monkeypatch.setattr(retrieval.reranker, "score", fake_score)
    assert ids(retrieval.search(store, "chrome", 1, "hybride", rerank=True)) == ["c3"]
    assert sorted(seen) == sorted(TEXTS)  # chaque candidat une seule fois


@pytest.mark.skipif(not reranker.available(), reason="modèle de reclassement absent")
def test_modele_de_reclassement_comprend_le_francais():
    good, bad = reranker.score(
        "Quelle est la hauteur maximale de stockage ?",
        ["La hauteur des stockages ne dépasse pas huit mètres.", "Le registre est tenu à la disposition de l'inspection."],
    )
    assert good > bad
