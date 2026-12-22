"""Tests de l'API, sans appel réseau ni clé réelle."""
import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models import FakeListChatModel

import api
import documents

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


def listing(client):
    return {d["filename"]: d for d in client.get("/api/documents").json()}


def chunk_texts():
    return sorted(documents.open_store(api.CHROMA_DIR).get()["documents"])


def admin(client, method, doc_id, **kwargs):
    return client.request(method, f"/api/documents/{doc_id}", headers={"X-Admin-Key": KEY}, **kwargs)


def pdf_file(name, text):
    return {"file": (name, make_pdf(text), "application/pdf")}


def test_upload_puis_question(client):
    response = upload(client)
    assert response.status_code == 200, response.text
    assert response.json()["chunks"] == 1
    assert client.get("/api/status").json() == {"documents": 1, "chunks": 1, "ready": True}
    assert client.post("/api/ask", json={"question": "Que dit le document ?"}).json() == {
        "answer": "réponse simulée", "sources": []}


def test_la_reponse_cite_le_fichier_et_la_page(client, monkeypatch):
    upload(client, name="arrete.pdf")
    monkeypatch.setattr(api, "ChatGroq", lambda **_: FakeListChatModel(responses=["Bonjour [S1]. Inventé [S9]."]))
    assert client.post("/api/ask", json={"question": "?"}).json() == {
        "answer": "Bonjour [1]. Inventé .",
        "sources": [{"ref": 1, "filename": "arrete.pdf", "page": 1}],
    }


@pytest.mark.parametrize("raw, expected", [
    ("a [S2] b [S1] c [S2]", "a [1] b [2] c [1]"),
    ("a [S2, S1]", "a [1][2]"),
    ("a (S2) b (S9)", "a [1] b (S9)"),
    ("a 【S2†L3-L5】", "a [1]"),
    ("article [3] inchangé [S2]", "article [3] inchangé [1]"),
])
def test_citations_renumerotees_dans_l_ordre(raw, expected):
    sources = {"S1": {"filename": "a.pdf", "page": 1}, "S2": {"filename": "b.pdf", "page": 4}}
    text, cited = api.resolve_citations(raw, sources)
    assert text == expected
    assert cited[0] == {"ref": 1, "filename": "b.pdf", "page": 4}


def test_question_sans_document(client):
    assert client.post("/api/ask", json={"question": "?"}).status_code == 400


def test_un_second_document_n_efface_pas_le_premier(client, uploads):
    upload(client, name="a.pdf", content=make_pdf("Alpha"))
    upload(client, name="b.pdf", content=make_pdf("Bravo"))
    assert list(listing(client)) == ["a.pdf", "b.pdf"]
    assert chunk_texts() == ["Alpha", "Bravo"]
    assert sorted(p.name for p in uploads.iterdir()) == ["a.pdf", "b.pdf"]


@pytest.mark.parametrize("content", [make_pdf("Version 2"), make_pdf("Version 1")])
def test_meme_nom_remplace_sans_doublon(client, content):
    first = upload(client, content=make_pdf("Version 1")).json()
    second = upload(client, content=content).json()
    assert second["replaced"] is True and second["doc_id"] == first["doc_id"]
    assert len(chunk_texts()) == 1


def test_remplacement_avec_un_autre_nom_garde_l_identifiant(client, uploads):
    doc_id = upload(client, name="arrete-v1.pdf", content=make_pdf("Version 1")).json()["doc_id"]
    response = admin(client, "PUT", doc_id, files=pdf_file("arrete-v2.pdf", "Version 2"))
    assert response.status_code == 200, response.text
    assert listing(client)["arrete-v2.pdf"]["doc_id"] == doc_id
    assert chunk_texts() == ["Version 2"]
    assert [p.name for p in uploads.iterdir()] == ["arrete-v2.pdf"]
    # L'ancien nom redevient libre et désigne un nouveau document.
    assert upload(client, name="arrete-v1.pdf").json()["doc_id"] != doc_id


def test_remplacement_vers_un_nom_deja_pris_refuse(client):
    doc_id = upload(client, name="a.pdf").json()["doc_id"]
    upload(client, name="b.pdf")
    assert admin(client, "PUT", doc_id, files=pdf_file("b.pdf", "x")).status_code == 409


def test_suppression_d_un_seul_document(client, uploads):
    doc_id = upload(client, name="a.pdf", content=make_pdf("Alpha")).json()["doc_id"]
    upload(client, name="b.pdf", content=make_pdf("Bravo"))
    assert admin(client, "DELETE", doc_id).status_code == 200
    assert chunk_texts() == ["Bravo"]
    assert [p.name for p in uploads.iterdir()] == ["b.pdf"]


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_document_inconnu(client, method):
    files = pdf_file("a.pdf", "x") if method == "PUT" else None
    assert admin(client, method, "inconnu", files=files).status_code == 404


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_modification_refusee_sans_cle(client, method):
    doc_id = upload(client).json()["doc_id"]
    assert client.request(method, f"/api/documents/{doc_id}").status_code in (401, 422)
    assert len(chunk_texts()) == 1


@pytest.mark.parametrize("content", [b"pas un pdf", make_pdf("")])
def test_pdf_inexploitable_conserve_l_ancienne_version(client, uploads, content):
    upload(client, content=make_pdf("Version 1"))
    assert upload(client, content=content).status_code == 400
    assert chunk_texts() == ["Version 1"]
    assert (uploads / "doc.pdf").read_bytes() == make_pdf("Version 1")
    assert [p.name for p in uploads.iterdir()] == ["doc.pdf"]


def test_panne_d_embedding_conserve_l_ancienne_version(client, uploads, monkeypatch):
    upload(client, content=make_pdf("Version 1"))

    class Broken(DeterministicFakeEmbedding):
        def embed_documents(self, texts):
            raise RuntimeError("quota dépassé")

    monkeypatch.setattr(api, "GoogleGenerativeAIEmbeddings", lambda **_: Broken(size=16))
    assert upload(client, content=make_pdf("Version 2")).status_code == 500
    assert chunk_texts() == ["Version 1"]
    assert (uploads / "doc.pdf").read_bytes() == make_pdf("Version 1")


def test_mise_a_niveau_d_un_ancien_index(client):
    store = documents.open_store(api.CHROMA_DIR, DeterministicFakeEmbedding(size=16))
    store.add_documents([Document(page_content="Ancien", metadata={"source": "./uploads/cv.pdf", "page": 0})])
    assert documents.migrate_legacy(store) == 1
    assert documents.migrate_legacy(store) == 0
    doc_id = listing(client)["cv.pdf"]["doc_id"]
    assert upload(client, name="cv.pdf", content=make_pdf("Nouveau")).json()["doc_id"] == doc_id
    assert chunk_texts() == ["Nouveau"]


def test_extraits_groupes_par_document_et_dans_l_ordre():
    docs = [
        Document(page_content="B", metadata={"source": "x.pdf", "page": 0, "start_index": 800}),
        Document(page_content="Z", metadata={"source": "y.pdf", "page": 0, "start_index": 0}),
        Document(page_content="A", metadata={"source": "x.pdf", "page": 0, "start_index": 0}),
    ]
    context, sources = api.format_context(docs)
    assert context == (
        "[Document : x.pdf]\n\n[S1] page 1\n\nA\n\nB\n\n"
        "[Document : y.pdf]\n\n[S2] page 1\n\nZ"
    )
    assert sources == {"S1": {"filename": "x.pdf", "page": 1}, "S2": {"filename": "y.pdf", "page": 1}}


class FakeStore:
    def __init__(self, size):
        self.size = size

    def get(self, limit):
        n = min(self.size, limit)
        return {
            "ids": [str(i) for i in range(n)],
            "documents": [f"texte {i}" for i in range(n)],
            "metadatas": [{"source": f"doc{i % 3}.pdf"} for i in range(n)],
        }

def test_small_index_is_sent_whole():
    chunks, scope = api.retrieve(FakeStore(api.FULL_CONTEXT_MAX_CHUNKS), "question")
    assert len(chunks) == api.FULL_CONTEXT_MAX_CHUNKS
    assert scope == api.FULL_SCOPE


def test_large_index_is_searched_and_flagged_partial(monkeypatch):
    monkeypatch.setattr(api.retrieval, "search", lambda store, question, k, mode, rerank: ["extrait"] * k)
    chunks, scope = api.retrieve(FakeStore(api.FULL_CONTEXT_MAX_CHUNKS + 1), "question")
    assert len(chunks) == api.TOP_K
    assert scope == api.PARTIAL_SCOPE



def test_chaque_page_a_son_repere():
    docs = [Document(page_content=t, metadata={"source": "x.pdf", "page": p}) for t, p in [("C", 6), ("A", 0), ("B", 0)]]
    context, sources = api.format_context(docs)
    assert sources == {"S1": {"filename": "x.pdf", "page": 1}, "S2": {"filename": "x.pdf", "page": 7}}
    assert context.index("page 7") < context.index("C")


def test_pied_de_page_aida_retire():
    page = "Distance de 20 m.\nAIDA - 07/12/2026 - seule la version publi??e au journal officiel fait foi\n"
    assert documents.PAGE_FOOTER.sub("", page).strip() == "Distance de 20 m."
    assert documents.PAGE_FOOTER.sub("", "Voir AIDA - la version qui fait foi") == "Voir AIDA - la version qui fait foi"


class QuotaStore:
    def __init__(self, failures, message):
        self.failures, self.message, self.added = failures, message, []

    def add_documents(self, chunks, ids):
        if self.failures:
            self.failures -= 1
            raise RuntimeError(self.message)
        self.added += ids


def test_quota_par_minute_on_patiente_puis_on_reessaie(monkeypatch):
    waits = []
    monkeypatch.setattr(documents.time, "sleep", waits.append)
    store = QuotaStore(2, "429 RESOURCE_EXHAUSTED. Please retry in 21.5s.")
    documents._add_batch(store, ["a"], ["1"])
    assert store.added == ["1"] and waits == [23.5, 23.5]


@pytest.mark.parametrize("message", ["RESOURCE_EXHAUSTED quota PerDay", "clé invalide"])
def test_autres_erreurs_non_reessayees(monkeypatch, message):
    monkeypatch.setattr(documents.time, "sleep", lambda s: pytest.fail("ne doit pas attendre"))
    with pytest.raises(RuntimeError):
        documents._add_batch(QuotaStore(1, message), ["a"], ["1"])
