"""Indexe un ou plusieurs PDF : python ingest.py fichier1.pdf fichier2.pdf"""
import os
import sys

from dotenv import load_dotenv
from langchain_google_genai import GoogleGenerativeAIEmbeddings

import documents


# --- Configuration ---
DEFAULT_PDF = "doc.pdf"
CHROMA_DIR = "./chroma_db"
EMBEDDING_MODEL = "gemini-embedding-001"


def main(paths: list[str]) -> None:
    """Add PDFs to the persistent store, replacing documents with the same name."""
    # Load environment variables from .env (expects GOOGLE_API_KEY)
    load_dotenv()
    store = documents.open_store(CHROMA_DIR, GoogleGenerativeAIEmbeddings(model=EMBEDDING_MODEL))

    for path in paths:
        if not os.path.exists(path):
            raise FileNotFoundError(f"Le fichier '{path}' est introuvable.")
        result = documents.index_document(store, path, os.path.basename(path))
        action = "remplacé" if result["replaced"] else "ajouté"
        print(f"{result['filename']} {action} : {result['pages']} pages, {result['chunks']} chunks.")


if __name__ == "__main__":
    main(sys.argv[1:] or [DEFAULT_PDF])
