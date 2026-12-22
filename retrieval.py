"""Recherche des extraits : vectorielle (le sens), BM25 (les mots exacts), ou les deux,
puis reclassement facultatif des candidats (voir reranker.py).

L'index BM25 est construit à partir de la collection Chroma, qui reste la seule
source de vérité : il est reconstruit dès qu'un document est ajouté, remplacé,
renommé ou supprimé.
"""
import re
import threading
import unicodedata

from langchain_core.documents import Document
from rank_bm25 import BM25Okapi

import reranker

MODES = ("vecteur", "bm25", "hybride")
CANDIDATES = 20  # extraits demandés à chaque recherche avant fusion
RERANK_POOL = 20  # candidats relus par le second modèle (le temps croît avec ce nombre)
RRF_K = 60  # valeur usuelle de la fusion par rangs (Reciprocal Rank Fusion)

STOPWORDS = frozenset("""
a au aux avec ce ces cette d dans de des du elle en est et eux il ils je l la le les leur leurs lui
m ma mais me mes mon n ne nos notre nous on ou par pas pour qu que quel quelle quelles quels qui
s sa se ses son sont sous sur t ta te tes ton tu un une vos votre vous y c j
doit doivent etre peut peuvent comment combien dont
""".split())

_lock = threading.Lock()
_cache = {"signature": None, "bm25": None, "chunks": []}


def tokenize(text: str) -> list[str]:
    """Minuscules, sans accents ni mots vides, pluriels réduits : « Les entrepôts » -> entrepot."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    text = re.sub(r"(?<=\d)[   ](?=\d{3}\b)", "", text)  # « 1 650 » -> 1650
    tokens = []
    for token in re.findall(r"[^\W_]+", text):
        if token in STOPWORDS:
            continue
        if len(token) > 3 and token[-1] in "sx" and not token.isdigit():
            token = token[:-1]
        tokens.append(token)
    return tokens


def _index(store):
    """Renvoie (index BM25, extraits), reconstruits si la collection a changé."""
    listing = store.get(include=["metadatas"])
    signature = hash(tuple(sorted(
        (i, m.get("source", ""), m.get("indexed_at", "")) for i, m in zip(listing["ids"], listing["metadatas"])
    )))
    with _lock:
        if signature != _cache["signature"]:
            data = store.get(include=["documents", "metadatas"])
            chunks = [Document(id=i, page_content=t, metadata=m)
                      for i, t, m in zip(data["ids"], data["documents"], data["metadatas"])]
            bm25 = BM25Okapi([tokenize(c.page_content) for c in chunks]) if chunks else None
            _cache.update(signature=signature, bm25=bm25, chunks=chunks)
        return _cache["bm25"], _cache["chunks"]


def bm25_search(store, question: str, k: int) -> list[Document]:
    bm25, chunks = _index(store)
    words = tokenize(question)
    if bm25 is None or not words:
        return []
    scores = bm25.get_scores(words)
    best = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)[:k]
    # Un extrait sans aucun mot de la question n'est pas un résultat.
    return [chunks[i] for i in best if scores[i] > 0]


def fuse(rankings, k: int) -> list[Document]:
    """Fusion par rangs : les scores des deux recherches ne sont pas comparables, leurs rangs oui."""
    scores, chunks = {}, {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, 1):
            key = chunk.metadata.get("chunk_id") or chunk.id
            chunks[key] = chunk
            scores[key] = scores.get(key, 0.0) + 1 / (RRF_K + rank)
    return [chunks[key] for key in sorted(scores, key=scores.get, reverse=True)[:k]]


def search(store, question: str, k: int, mode: str = "hybride", rerank: bool = False) -> list[Document]:
    if mode not in MODES:
        raise ValueError(f"Mode de recherche inconnu : {mode}")
    depth = max(k, CANDIDATES) if rerank or mode == "hybride" else k
    rankings = []
    if mode != "bm25":
        rankings.append(store.similarity_search(question, k=depth))
    if mode != "vecteur":
        rankings.append(bm25_search(store, question, depth))
    if not rerank:
        return fuse(rankings, k) if mode == "hybride" else rankings[0]
    candidates = fuse(rankings, RERANK_POOL)
    scores = reranker.score(question, [c.page_content for c in candidates])
    order = sorted(range(len(candidates)), key=lambda i: scores[i], reverse=True)
    return [candidates[i] for i in order[:k]]
