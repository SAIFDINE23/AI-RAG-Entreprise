"""Gestion des documents dans la collection Chroma : ajouter, lister, remplacer, supprimer.

La collection est la seule source de vérité : chaque chunk porte l'identifiant
de son document (`doc_id`), qui reste stable quand le contenu est remplacé.
"""
import hashlib
import logging
import re
import threading
import time
from datetime import datetime, timezone

from langchain_chroma import Chroma
from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter

BATCH_SIZE = 90  # l'offre gratuite de Gemini accepte 100 extraits par minute
MAX_QUOTA_WAITS = 10  # attentes consécutives avant d'abandonner

logger = logging.getLogger(__name__)

# Pied de page ajouté par l'export PDF d'AIDA sur chaque page.
PAGE_FOOTER = re.compile(r"(?m)^AIDA - \d{2}/\d{2}/\d{4} - seule la version .*fait foi\s*$")

_lock = threading.Lock()


class UnreadablePDF(ValueError):
    """Le fichier n'est pas un PDF exploitable."""


class DuplicateName(ValueError):
    """Un autre document porte déjà ce nom."""


def open_store(chroma_dir: str, embeddings=None) -> Chroma:
    """Sans `embeddings`, la base permet de lister et supprimer, pas d'indexer ni chercher."""
    return Chroma(persist_directory=chroma_dir, embedding_function=embeddings)


def list_documents(store: Chroma) -> list[dict]:
    documents = {}
    for meta in store.get(include=["metadatas"])["metadatas"]:
        doc_id = meta.get("doc_id")
        if doc_id is None:
            continue
        doc = documents.setdefault(doc_id, {
            "doc_id": doc_id,
            "filename": meta["source"],
            "pages": meta.get("total_pages", 0),
            "chunks": 0,
            "indexed_at": meta.get("indexed_at", ""),
        })
        doc["chunks"] += 1
    return sorted(documents.values(), key=lambda d: d["filename"].casefold())


def _new_doc_id(filename: str, taken: set[str]) -> str:
    base = hashlib.sha256(filename.casefold().encode()).hexdigest()[:12]
    doc_id, n = base, 2
    while doc_id in taken:
        doc_id, n = f"{base}-{n}", n + 1
    return doc_id


def _load_chunks(path: str):
    try:
        pages = PyPDFLoader(path).load()
    except Exception as e:
        raise UnreadablePDF(f"PDF illisible : {e}") from e
    for page in pages:
        page.page_content = PAGE_FOOTER.sub("", page.page_content).strip()
    splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200, add_start_index=True)
    chunks = splitter.split_documents(pages)
    if not chunks:
        raise UnreadablePDF("Aucun texte extractible dans ce PDF (document scanné ?).")
    return chunks, len(pages)


def _add_batch(store: Chroma, chunks, ids) -> None:
    """Enregistre un paquet, en patientant si le quota par minute est atteint."""
    for attempt in range(MAX_QUOTA_WAITS + 1):
        try:
            store.add_documents(chunks, ids=ids)
            return
        except Exception as e:
            message = str(e)
            # Un quota journalier épuisé ne se débloque pas en attendant quelques secondes.
            if "RESOURCE_EXHAUSTED" not in message or "PerDay" in message or attempt == MAX_QUOTA_WAITS:
                raise
            delay = re.search(r"retry in ([0-9.]+)s", message)
            seconds = float(delay.group(1)) + 2 if delay else 60
            logger.info(f"Quota d'embedding atteint, nouvel essai dans {seconds:.0f} s")
            time.sleep(seconds)


def index_document(store: Chroma, path: str, filename: str, doc_id: str | None = None) -> dict:
    """Ajoute un document, ou le remplace s'il existe déjà.

    Sans `doc_id`, un document du même nom est remplacé. Avec `doc_id`, ce document
    est remplacé même si le nouveau fichier porte un autre nom.
    Les anciens chunks ne sont supprimés qu'une fois les nouveaux enregistrés.
    """
    chunks, total_pages = _load_chunks(path)
    with open(path, "rb") as f:
        version = hashlib.sha256(f.read()).hexdigest()[:12]

    with _lock:
        existing = {d["doc_id"]: d for d in list_documents(store)}
        same_name = next((i for i, d in existing.items() if d["filename"].casefold() == filename.casefold()), None)
        if doc_id is None:
            doc_id = same_name or _new_doc_id(filename, set(existing))
        elif doc_id not in existing:
            raise KeyError(doc_id)
        elif same_name and same_name != doc_id:
            raise DuplicateName(f"Un autre document s'appelle déjà « {filename} ».")

        indexed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        ids = [f"{doc_id}-{version}-{i:05d}" for i in range(len(chunks))]
        for chunk, chunk_id in zip(chunks, ids):
            chunk.metadata.update(
                doc_id=doc_id, chunk_id=chunk_id, source=filename,
                total_pages=total_pages, indexed_at=indexed_at,
            )

        old_ids = set(store.get(where={"doc_id": doc_id}, include=[])["ids"])
        try:
            for start in range(0, len(chunks), BATCH_SIZE):
                end = start + BATCH_SIZE
                _add_batch(store, chunks[start:end], ids[start:end])
        except Exception:
            partial = list(set(ids) - old_ids)
            if partial:
                store.delete(ids=partial)
            raise
        stale = list(old_ids - set(ids))
        if stale:
            store.delete(ids=stale)

    previous = existing.get(doc_id)
    return {
        "doc_id": doc_id,
        "filename": filename,
        "pages": total_pages,
        "chunks": len(chunks),
        "replaced": previous is not None,
        "previous_filename": previous["filename"] if previous else None,
    }


def delete_document(store: Chroma, doc_id: str) -> str:
    """Supprime un document et renvoie son nom de fichier."""
    with _lock:
        found = store.get(where={"doc_id": doc_id}, include=["metadatas"])
        if not found["ids"]:
            raise KeyError(doc_id)
        store.delete(ids=found["ids"])
    return found["metadatas"][0]["source"]


def migrate_legacy(store: Chroma) -> int:
    """Ajoute `doc_id` aux chunks indexés avant le multi-documents, sans recalculer les vecteurs."""
    with _lock:
        found = store.get(include=["metadatas"])
        ids, metadatas = [], []
        for chunk_id, meta in zip(found["ids"], found["metadatas"]):
            if meta.get("doc_id"):
                continue
            filename = meta.get("source", "document.pdf").replace("\\", "/").split("/")[-1]
            ids.append(chunk_id)
            metadatas.append({**meta, "source": filename, "chunk_id": chunk_id,
                              "doc_id": _new_doc_id(filename, set())})
        if ids:
            store._collection.update(ids=ids, metadatas=metadatas)
    return len(ids)
