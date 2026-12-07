"""Tests de l'API, sans appel réseau ni clé réelle."""
import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models import FakeListChatModel

import api

KEY = "cle-de-test"


def make_pdf(text: str) -> bytes:
    """Construit un PDF minimal d'une page contenant `text`."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)
    return bytes(out)


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    """Isole les fichiers, la base et l'état global, et remplace les modèles distants."""
    directory = tmp_path / "app" / "uploads"
    directory.mkdir(parents=True)
    monkeypatch.setattr(api, "UPLOAD_DIR", str(directory))
    monkeypatch.setattr(api, "CHROMA_DIR", str(tmp_path / "app" / "chroma_db"))
    monkeypatch.setattr(api, "qa_chain", None)
    monkeypatch.setattr(api, "doc_info", {"filename": None, "pages": 0, "chunks": 0, "ready": False})
    monkeypatch.setattr(api, "GoogleGenerativeAIEmbeddings", lambda **_: DeterministicFakeEmbedding(size=16))
    monkeypatch.setattr(api, "ChatGroq", lambda **_: FakeListChatModel(responses=["réponse simulée"]))
    monkeypatch.setenv("ADMIN_API_KEY", KEY)
    return directory


@pytest.fixture
def client(uploads):
    # Sans bloc `with` : le lifespan (qui lit .env) n'est pas exécuté.
    return TestClient(api.app)


def upload(client, name="doc.pdf", content=None, key=KEY):
    headers = {"X-Admin-Key": key} if key else {}
    content = make_pdf("Bonjour") if content is None else content
    return client.post("/api/upload", files={"file": (name, content, "application/pdf")}, headers=headers)


@pytest.mark.parametrize("key", [None, "mauvaise-cle"])
def test_upload_refuse_sans_bonne_cle(client, uploads, key):
    assert upload(client, key=key).status_code == 401
    assert list(uploads.iterdir()) == []


def test_upload_desactive_sans_cle_configuree(client, monkeypatch):
    monkeypatch.delenv("ADMIN_API_KEY")
    assert upload(client).status_code == 503


@pytest.mark.parametrize("name", ["../../evil.pdf", "..\\..\\evil.pdf", "/tmp/evil.pdf"])
def test_nom_de_fichier_ne_sort_pas_du_dossier(client, uploads, name):
    assert upload(client, name=name).status_code == 200
    assert [p.name for p in uploads.iterdir()] == ["evil.pdf"]
    assert [p for p in uploads.parent.parent.rglob("evil.pdf")] == [uploads / "evil.pdf"]


@pytest.mark.parametrize("name", ["notes.txt", ".pdf", "..", "script.pdf.exe"])
def test_nom_invalide_refuse(client, name):
    assert upload(client, name=name).status_code == 400


def test_fichier_trop_volumineux_refuse(client, uploads, monkeypatch):
    monkeypatch.setattr(api, "MAX_UPLOAD_BYTES", 10)
    assert upload(client, content=b"x" * 11).status_code == 413
    assert list(uploads.iterdir()) == []


def test_upload_puis_question(client):
    response = upload(client)
    assert response.status_code == 200, response.text
    assert response.json()["chunks"] == 1
    assert client.get("/api/status").json()["ready"] is True
    assert client.post("/api/ask", json={"question": "Que dit le document ?"}).json() == {"answer": "réponse simulée"}


def test_question_sans_document(client):
    assert client.post("/api/ask", json={"question": "?"}).status_code == 400


def test_extraits_remis_dans_l_ordre_du_document():
    docs = [
        Document(page_content="C", metadata={"page": 1, "start_index": 0}),
        Document(page_content="B", metadata={"page": 0, "start_index": 800}),
        Document(page_content="A", metadata={"page": 0, "start_index": 0}),
    ]
    assert api.format_context(docs) == "A\n\nB\n\nC"
