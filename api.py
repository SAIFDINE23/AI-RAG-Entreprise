import os
import re
import secrets
import logging
import tempfile
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, HTTPException, Header, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_groq import ChatGroq
from langchain_core.prompts import PromptTemplate
from langchain_core.runnables import RunnableLambda, RunnablePassthrough
from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser

import documents
import reranker
import retrieval

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# --- Configuration ---
CHROMA_DIR = "./chroma_db"
UPLOAD_DIR = "./uploads"
EMBEDDING_MODEL = "gemini-embedding-001"
LLM_MODEL = "openai/gpt-oss-120b"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
TOP_K = 4
SEARCH_MODE = "hybride"  # voir retrieval.MODES
RERANK = True  # reclasser les candidats avec un second modèle (voir reranker.py)
# Jusqu'à cette taille d'index, le modèle reçoit tout : aucun passage ne peut être oublié.
FULL_CONTEXT_MAX_CHUNKS = 20

FULL_SCOPE = "Le contexte contient l'intégralité de tous les documents chargés."
PARTIAL_SCOPE = (
    "Le contexte ne contient que quelques extraits des documents. L'absence d'une information "
    "dans ces extraits ne prouve rien : n'affirme jamais qu'elle figure \"uniquement\" dans un "
    "document ou qu'aucun autre ne la contient, et précise que la liste peut être incomplète."
)

def format_context(docs):
    """Group chunks by document (best match first), each group in reading order.

    Chaque page reçoit un repère (S1, S2...) que le modèle cite. Retourne le texte
    du contexte et la table repère -> (fichier, page).
    """
    groups = {}
    for d in docs:
        groups.setdefault(d.metadata.get("source", "inconnu"), []).append(d)
    blocks, sources = [], {}
    for source, chunks in groups.items():
        chunks.sort(key=lambda d: (d.metadata.get("page", 0), d.metadata.get("start_index", 0)))
        parts, current = [f"[Document : {source}]"], None
        for d in chunks:
            # Chroma compte les pages à partir de 0, le lecteur PDF à partir de 1.
            page = d.metadata["page"] + 1 if "page" in d.metadata else None
            if current is None or sources[current]["page"] != page:
                current = f"S{len(sources) + 1}"
                sources[current] = {"filename": source, "page": page}
                parts.append(f"[{current}]" + (f" page {page}" if page else ""))
            parts.append(d.page_content)
        blocks.append("\n\n".join(parts))
    return "\n\n".join(blocks), sources


# Accepte aussi les variantes que produisent certains modèles : 【S1】, [S1, S2], 【S1†L3-L5】.
# Le modèle écrit parfois le repère entre parenthèses : (S1).
PAREN_CITATION = re.compile(r"\(\s*(S\d+(?:\s*[,;]\s*S\d+)*)\s*\)")
CITATION = re.compile(r"[\[【]\s*(S\d+(?:\s*[,;]\s*S\d+)*)[^\[\]【】]*[\]】]")


def resolve_citations(answer, sources):
    """Renumérote les repères cités ([1], [2]...) et supprime ceux qui n'existent pas."""
    numbers = {}

    def replace(match):
        refs = []
        for label in re.findall(r"S\d+", match.group(1) or match.group(2)):
            if label in sources:
                refs.append(f"[{numbers.setdefault(label, len(numbers) + 1)}]")
        # Un « (S9) » inconnu peut venir du document lui-même : on le laisse.
        if not refs and match.group(0).startswith("("):
            return match.group(0)
        return "".join(refs)

    either = re.compile(f"{CITATION.pattern}|{PAREN_CITATION.pattern}")
    text = either.sub(replace, answer)
    return text, [{"ref": n, **sources[label]} for label, n in numbers.items()]


def retrieve(vectorstore, question):
    """Return (chunks, scope note): the whole index when it is small, else the closest chunks."""
    data = vectorstore.get(limit=FULL_CONTEXT_MAX_CHUNKS + 1)
    if len(data["ids"]) <= FULL_CONTEXT_MAX_CHUNKS:
        chunks = [Document(page_content=t, metadata=m) for t, m in zip(data["documents"], data["metadatas"])]
        chunks.sort(key=lambda d: d.metadata.get("source", ""))
        return chunks, FULL_SCOPE
    rerank = RERANK and reranker.available()
    if RERANK and not rerank:
        logging.getLogger(__name__).warning("Modèle de reclassement absent de %s", reranker.MODEL_DIR)
    return retrieval.search(vectorstore, question, TOP_K, SEARCH_MODE, rerank), PARTIAL_SCOPE


def build_chain(vectorstore):
    """Build the RAG chain from a vector store."""
    llm = ChatGroq(model=LLM_MODEL, temperature=0)

    prompt = PromptTemplate(
        template="""Tu es un assistant expert en analyse de documents. Réponds à la question en te basant UNIQUEMENT sur le contexte fourni.
Si le contexte ne contient pas assez d'informations, dis-le clairement.
Le contexte peut venir de plusieurs documents, chacun introduit par "[Document : nom]". N'attribue jamais à un document une information tirée d'un autre.
{scope}
N'ajoute aucune supposition ni déduction : pas de "probablement", et aucun détail, outil ou méthode que le contexte ne rattache pas explicitement à l'élément demandé.
Réponds de manière concise et précise, avec des phrases ou des listes à puces. N'utilise jamais de tableaux ni de titres Markdown.
Après chaque affirmation, cite le repère du passage qui la justifie, par exemple [S1] ou [S2][S3]. N'utilise que les repères présents dans le contexte, et n'en mets aucun si le contexte ne permet pas de répondre.

Contexte:
{context}

Question: {question}

Réponse:""",
        input_variables=["context", "question", "scope"],
    )

    def gather(question):
        chunks, scope = retrieve(vectorstore, question)
        context, sources = format_context(chunks)
        return {"context": context, "question": question, "scope": scope, "sources": sources}

    def finalize(state):
        answer, sources = resolve_citations(state["answer"], state["sources"])
        return {"answer": answer, "sources": sources}

    return (
        RunnableLambda(gather)
        | RunnablePassthrough.assign(answer=prompt | llm | StrOutputParser())
        | RunnableLambda(finalize)
    )


def safe_filename(name: str | None) -> str:
    """Reduce a client-supplied filename to a harmless PDF basename."""
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = re.sub(r"[^\w.\- ()]", "_", base).strip(" .")
    stem, ext = os.path.splitext(base)
    if ext.lower() != ".pdf" or not stem:
        raise HTTPException(status_code=400, detail="Seuls les fichiers PDF sont acceptés.")
    return stem[:100] + ext


def require_admin(x_admin_key: str | None = Header(default=None)) -> None:
    """Protect routes that modify the index. Closed if no key is configured."""
    expected = os.environ.get("ADMIN_API_KEY", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Upload désactivé : ADMIN_API_KEY n'est pas configurée.")
    if not secrets.compare_digest((x_admin_key or "").encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Clé d'administration absente ou incorrecte.")


def get_embeddings():
    return GoogleGenerativeAIEmbeddings(model=EMBEDDING_MODEL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: upgrade an index created before multi-document support."""
    load_dotenv()
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    try:
        migrated = documents.migrate_legacy(documents.open_store(CHROMA_DIR))
        if migrated:
            logger.info(f"Index existant mis à niveau ({migrated} chunks)")
    except Exception:
        logger.exception("Impossible de lire la base existante")
    yield


app = FastAPI(title="Enterprise RAG Assistant", lifespan=lifespan)


# --- Models ---
class Question(BaseModel):
    question: str


class Source(BaseModel):
    ref: int
    filename: str
    page: int | None


class Answer(BaseModel):
    answer: str
    sources: list[Source]


class IndexStatus(BaseModel):
    documents: int
    chunks: int
    ready: bool


class DocumentInfo(BaseModel):
    doc_id: str
    filename: str
    pages: int
    chunks: int
    indexed_at: str


# --- Routes ---
# Routes en `def` : FastAPI les exécute dans un thread, le serveur reste disponible.
@app.get("/")
def root():
    return FileResponse("static/index.html")


@app.get("/api/status", response_model=IndexStatus)
def status():
    docs = documents.list_documents(documents.open_store(CHROMA_DIR))
    chunks = sum(d["chunks"] for d in docs)
    return IndexStatus(documents=len(docs), chunks=chunks, ready=chunks > 0)


@app.get("/api/documents", response_model=list[DocumentInfo])
def list_documents():
    return documents.list_documents(documents.open_store(CHROMA_DIR))


def ingest_upload(file: UploadFile, doc_id: str | None = None) -> dict:
    """Validate, index, then store an uploaded PDF. The old version survives any failure."""
    filename = safe_filename(file.filename)
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"PDF trop volumineux (maximum {MAX_UPLOAD_BYTES // (1024 * 1024)} Mo).")

    handle, temp_path = tempfile.mkstemp(dir=UPLOAD_DIR, suffix=".part")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(content)
        store = documents.open_store(CHROMA_DIR, get_embeddings())
        result = documents.index_document(store, temp_path, filename, doc_id)
        os.replace(temp_path, os.path.join(UPLOAD_DIR, filename))
    except documents.UnreadablePDF as e:
        raise HTTPException(status_code=400, detail=str(e))
    except documents.DuplicateName as e:
        raise HTTPException(status_code=409, detail=str(e))
    except KeyError:
        raise HTTPException(status_code=404, detail="Document introuvable.")
    except Exception as e:
        logger.exception("Erreur d'indexation")
        raise HTTPException(status_code=500, detail=f"Erreur lors de l'analyse : {e}")
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

    previous = result.pop("previous_filename")
    if previous and previous != filename:
        remove_upload(previous)
    action = "remplacé" if result["replaced"] else "ajouté"
    logger.info(f"Document {action}: {filename} ({result['chunks']} chunks)")
    return {"message": f"'{filename}' {action}", **result}


def remove_upload(filename: str) -> None:
    path = os.path.join(UPLOAD_DIR, os.path.basename(filename))
    if os.path.isfile(path):
        os.remove(path)


@app.post("/api/upload", dependencies=[Depends(require_admin)])
def upload_pdf(file: UploadFile = File(...)):
    """Add a PDF, or replace the document with the same name."""
    return ingest_upload(file)


@app.put("/api/documents/{doc_id}", dependencies=[Depends(require_admin)])
def replace_document(doc_id: str, file: UploadFile = File(...)):
    """Replace one document, keeping its identifier."""
    return ingest_upload(file, doc_id)


@app.delete("/api/documents/{doc_id}", dependencies=[Depends(require_admin)])
def delete_document(doc_id: str):
    try:
        filename = documents.delete_document(documents.open_store(CHROMA_DIR), doc_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Document introuvable.")
    remove_upload(filename)
    return {"message": f"'{filename}' supprimé"}


@app.post("/api/ask", response_model=Answer)
def ask(payload: Question):
    """Answer a question from all indexed documents."""
    if not documents.list_documents(documents.open_store(CHROMA_DIR)):
        raise HTTPException(status_code=400, detail="Aucun document chargé. Veuillez d'abord uploader un PDF.")
    try:
        chain = build_chain(documents.open_store(CHROMA_DIR, get_embeddings()))
        return Answer(**chain.invoke(payload.question))
    except Exception as e:
        logger.exception("Erreur de génération")
        raise HTTPException(status_code=500, detail=str(e))


# Serve static files — MUST be after all API routes
app.mount("/static", StaticFiles(directory="static"), name="static")
