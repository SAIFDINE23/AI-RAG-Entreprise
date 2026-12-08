"""Vérifie les preuves du jeu de test dans les PDF et génère les fichiers d'évaluation.

Chaque phrase de preuve doit exister dans le document indiqué ; le numéro de page
est calculé ici, jamais saisi à la main.

    python eval/build_questions.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT))

from langchain_community.document_loaders import PyPDFLoader  # noqa: E402

from documents import PAGE_FOOTER  # noqa: E402
from questions_source import QUESTIONS  # noqa: E402

DOCUMENTS = {
    "entrepots": "arrete-2017-04-11-entrepots-1510.pdf",
    "polymeres": "arrete-2010-04-15-polymeres-2662.pdf",
    "papier": "arrete-2020-09-10-pate-a-papier.pdf",
}


def normalize(text):
    return " ".join(text.replace("’", "'").split())


def main():
    pages = {
        key: [normalize(PAGE_FOOTER.sub("", p.page_content)) for p in PyPDFLoader(str(ROOT / "corpus" / name)).load()]
        for key, name in DOCUMENTS.items()
    }
    records, errors = [], []
    for number, (kind, question, answer, proofs, check) in enumerate(QUESTIONS, 1):
        found = []
        for key, phrase in proofs:
            matches = [n for n, text in enumerate(pages[key], 1) if normalize(phrase) in text]
            if not matches:
                errors.append(f"Q{number}: phrase introuvable dans {key} : {phrase}")
                continue
            found.append({"document": DOCUMENTS[key], "pages": matches, "phrase": phrase})
        records.append({"id": f"Q{number:02d}", "type": kind, "question": question,
                        "reponse_attendue": answer, "preuves": found, "verif": check})
    if errors:
        sys.exit("\n".join(errors))

    out = ROOT / "eval"
    with open(out / "questions.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in records)

    lines = ["# Questions à vérifier", "",
             "Pour chaque question : ouvre le PDF à la page indiquée, vérifie la réponse, puis coche.",
             "Le numéro est celui du lecteur PDF.", ""]
    for r in records:
        lines += [f"## {r['id']} ({r['type']})", "", f"**{r['question']}**", "",
                  f"Réponse attendue : {r['reponse_attendue']}", ""]
        for p in r["preuves"]:
            where = ", ".join(map(str, p["pages"]))
            lines += [f"- `{p['document']}`, page {where} : « {p['phrase']} »"]
        if not r["preuves"]:
            lines += ["- Aucune preuve : l'application doit dire qu'elle ne sait pas."]
        lines += ["", "- [ ] vérifié", ""]
    (out / "questions_a_verifier.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(records)} questions écrites, toutes les preuves ont été trouvées.")


if __name__ == "__main__":
    main()
