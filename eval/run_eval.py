"""Mesure la recherche et les réponses de l'application sur le jeu de test.

    python eval/run_eval.py --nom baseline              # recherche + réponses
    python eval/run_eval.py --nom essai --sans-reponses  # recherche seule (sans Groq)

La base est reconstruite à chaque fois avec les seuls documents du jeu de test.
Les vecteurs sont mis en cache dans eval/.cache pour ne pas consommer le quota.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from langchain_core.embeddings import Embeddings  # noqa: E402

import api  # noqa: E402
import documents  # noqa: E402
import reranker  # noqa: E402
import retrieval  # noqa: E402

EVAL = ROOT / "eval"
CACHE_FILE = EVAL / ".cache" / "embeddings.json"
DEPTH = 20  # profondeur utilisée pour situer le bon extrait

REFUSAL = re.compile(
    r"ne (le )?(mentionne|précise|contient|permet|fournit|indique|donne|dit|comporte)|aucun(e)? "
    r"(information|montant|règle|valeur|indication|mention|extrait|disposition)|pas (assez )?d['e]|ne figure|pas mentionné"
)


class CachedEmbeddings(Embeddings):
    def __init__(self, model):
        self.model = model
        self.cache = json.loads(CACHE_FILE.read_text(encoding="utf-8")) if CACHE_FILE.exists() else {}
        self._remote = None

    @staticmethod
    def key(model, kind, text):
        return hashlib.sha256(f"{model}\0{kind}\0{text}".encode()).hexdigest()

    @property
    def remote(self):
        if self._remote is None:
            self._remote = api.get_embeddings()
        return self._remote

    def save(self):
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        # Écriture atomique : un arrêt en cours d'écriture ne doit pas corrompre le cache.
        tmp = CACHE_FILE.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.cache), encoding="utf-8")
        tmp.replace(CACHE_FILE)

    def embed_documents(self, texts):
        keys = [self.key(self.model, "document", t) for t in texts]
        missing = [(k, t) for k, t in zip(keys, texts) if k not in self.cache]
        if missing:
            vectors = self.remote.embed_documents([t for _, t in missing])
            self.cache.update({k: v for (k, _), v in zip(missing, vectors)})
            self.save()
        return [self.cache[k] for k in keys]

    def embed_query(self, text):
        key = self.key(self.model, "question", text)
        if key not in self.cache:
            self.cache[key] = self.remote.embed_query(text)
            self.save()
        return self.cache[key]


def normalize(text):
    text = text.replace("’", "'").replace("‑", "-")
    text = " ".join(text.split())  # couvre aussi les espaces insécables
    return re.sub(r"(?<=\d) (?=\d{3}\b)", "", text)


def retrieval_scores(chunks, proofs):
    """Rang (1 = premier) du premier extrait contenant chaque preuve, None s'il manque."""
    ranks = []
    for proof in proofs:
        phrase = normalize(proof["phrase"])
        ranks.append(next((
            rank for rank, chunk in enumerate(chunks, 1)
            if chunk.metadata["source"] == proof["document"]
            and chunk.metadata["page"] + 1 in proof["pages"]
            and phrase in normalize(chunk.page_content)
        ), None))
    return ranks


def classify(answer, check, kind):
    """Verdict automatique. « à relire » : les valeurs sont ambiguës, un humain doit trancher."""
    text = normalize(answer).lower()
    refused = bool(REFUSAL.search(text))
    if kind == "hors_corpus":
        return "juste" if refused else "inventé"
    found = [bool(re.search(p, text)) for p in check["attendu"]]
    if all(found):
        trap = any(re.search(p, text) for p in check.get("interdit", []))
        return "à relire" if trap or refused else "juste"
    if refused and not any(found):
        return "refus à tort"
    return "partiel" if any(found) else "faux"


def ask_with_retry(chain, question):
    for attempt in range(6):
        try:
            start = time.perf_counter()
            result = chain.invoke(question)
            return result, time.perf_counter() - start
        except Exception as e:
            if "429" not in str(e) and "rate_limit" not in str(e) or attempt == 5:
                raise
            print("   quota Groq atteint, attente 30 s", flush=True)
            time.sleep(30)


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def p95(values):
    values = sorted(values)
    return values[max(0, -(-95 * len(values) // 100) - 1)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--nom", required=True, help="nom de la mesure, ex. baseline")
    parser.add_argument("--sans-reponses", action="store_true", help="ne mesurer que la recherche")
    parser.add_argument("--recherche", choices=retrieval.MODES, default=api.SEARCH_MODE)
    parser.add_argument("--rerank", choices=("oui", "non"), default="oui" if api.RERANK else "non")
    args = parser.parse_args()
    api.SEARCH_MODE = args.recherche
    api.RERANK = args.rerank == "oui"
    if api.RERANK and not reranker.available():
        sys.exit(f"Modèle de reclassement absent de {reranker.MODEL_DIR}")
    load_dotenv(ROOT / ".env")

    questions = [json.loads(l) for l in (EVAL / "questions.jsonl").read_text(encoding="utf-8").splitlines()]
    files = sorted({p["document"] for q in questions for p in q["preuves"]})
    store = documents.open_store(tempfile.mkdtemp(), CachedEmbeddings(api.EMBEDDING_MODEL))
    for name in files:
        info = documents.index_document(store, str(ROOT / "corpus" / name), name)
        print(f"indexé : {name} ({info['chunks']} extraits)", flush=True)

    chain = None if args.sans_reponses else api.build_chain(store)
    if api.RERANK:
        reranker.score("préchauffage", ["préchauffage"])  # le chargement ne compte pas dans la latence
    results = []
    for q in questions:
        store.embeddings.embed_query(q["question"])  # vecteur mis en cache avant de chronométrer
        start = time.perf_counter()
        retrieval.search(store, q["question"], api.TOP_K, args.recherche, api.RERANK)
        search_seconds = time.perf_counter() - start
        found = retrieval.search(store, q["question"], DEPTH, args.recherche, api.RERANK)
        record = {"id": q["id"], "type": q["type"], "question": q["question"],
                  "rangs": retrieval_scores(found, q["preuves"]), "recherche_s": round(search_seconds, 3)}
        expected = {p["document"] for p in q["preuves"]}
        if expected:
            record["precision_document"] = mean(c.metadata["source"] in expected for c in found[:api.TOP_K])
        if chain:
            # Les extraits que le modèle va lire (même chemin que la chaîne) : RAGAS en a besoin.
            sent, _ = api.retrieve(store, q["question"])
            result, seconds = ask_with_retry(chain, q["question"])
            # Avec le nom du document et la page, comme le modèle les voit dans son contexte.
            record.update(contextes=[f"[Document : {c.metadata['source']}, page {c.metadata['page'] + 1}]\n{c.page_content}"
                                     for c in sent],
                          reponse=result["answer"], sources=result["sources"], secondes=round(seconds, 2),
                          verdict=classify(result["answer"], q["verif"], q["type"]))
        results.append(record)
        print(q["id"], record["rangs"], record.get("verdict", ""), flush=True)

    answerable = [r for r in results if r["type"] != "hors_corpus"]
    ranks = [rank for r in answerable for rank in r["rangs"]]
    summary = {
        "recherche": args.recherche,
        "rerank": args.rerank,
        "extraits_transmis": api.TOP_K,
        f"rappel@{api.TOP_K}": mean(mean(x is not None and x <= api.TOP_K for x in r["rangs"]) for r in answerable),
        "rappel@5": mean(mean(x is not None and x <= 5 for x in r["rangs"]) for r in answerable),
        f"rappel@{DEPTH}": mean(mean(x is not None for x in r["rangs"]) for r in answerable),
        "mrr": mean(1 / x if x else 0 for x in ranks),
        "precision_document": mean(r["precision_document"] for r in answerable),
        "latence_recherche_p95_s": p95(r["recherche_s"] for r in results),
    }
    if chain:
        outside = [r for r in results if r["type"] == "hors_corpus"]
        summary.update({
            "reponses_justes": mean(r["verdict"] == "juste" for r in answerable),
            "refus_a_tort": mean(r["verdict"] == "refus à tort" for r in answerable),
            "reponses_inventees_hors_corpus": mean(r["verdict"] == "inventé" for r in outside),
            "latence_p95_s": p95(r["secondes"] for r in results),
        })

    out = EVAL / "results"
    out.mkdir(exist_ok=True)
    (out / f"{args.nom}.json").write_text(
        json.dumps({"resume": summary, "questions": results}, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = [f"# Mesure « {args.nom} »", "", f"{len(results)} questions, {len(files)} documents.", "",
             "| Mesure | Valeur |", "|---|---|"]
    for key, value in summary.items():
        shown = value if key in ("recherche", "rerank", "extraits_transmis") or key.startswith("latence") else (
            f"{value:.2f}" if key == "mrr" else f"{value:.0%}")
        lines.append(f"| {key} | {shown} |")
    lines += ["", f"| Question | Type | Rang des preuves (— : absent des {DEPTH}) | Verdict |", "|---|---|---|---|"]
    for r in results:
        shown = ", ".join(str(x) if x else "—" for x in r["rangs"]) or "sans objet"
        lines.append(f"| {r['id']} | {r['type']} | {shown} | {r.get('verdict', '')} |")
    (out / f"{args.nom}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
