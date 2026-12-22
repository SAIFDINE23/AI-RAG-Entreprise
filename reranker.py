"""Reclassement : un second modèle relit la question avec chaque extrait candidat.

La recherche compare des résumés calculés séparément (vecteurs, mots). Ce modèle
(cross-encoder) lit la question et l'extrait ensemble : plus précis, mais trop
lent pour toute la base, d'où son usage sur les seuls candidats.

Modèle : cross-encoder/mmarco-mMiniLMv2-L12-H384-v1 (multilingue, Apache-2.0),
version ONNX compressée, téléchargé à la construction de l'image Docker.
"""
import os
import threading
from pathlib import Path

MODEL_DIR = Path(os.getenv("RERANKER_DIR", "/opt/models/reranker"))
MODEL_FILE = "onnx/model_quint8_avx2.onnx"
MAX_TOKENS = 512
BATCH_SIZE = 8

_lock = threading.Lock()
_loaded = None


def available() -> bool:
    return (MODEL_DIR / MODEL_FILE).is_file() and (MODEL_DIR / "tokenizer.json").is_file()


def cpu_count() -> int:
    """Nombre de CPU réellement alloués : dans Docker, os.cpu_count() ignore la limite."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            return max(1, int(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return os.cpu_count() or 1


def _load():
    global _loaded
    with _lock:
        if _loaded is None:
            import onnxruntime
            from tokenizers import Tokenizer

            tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
            tokenizer.enable_truncation(max_length=MAX_TOKENS)
            tokenizer.enable_padding(pad_id=tokenizer.token_to_id("<pad>"), pad_token="<pad>")
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = cpu_count()
            session = onnxruntime.InferenceSession(
                str(MODEL_DIR / MODEL_FILE), options, providers=["CPUExecutionProvider"]
            )
            _loaded = tokenizer, session
    return _loaded


def score(question: str, texts: list[str]) -> list[float]:
    """Un score par texte : plus il est élevé, plus le texte répond à la question."""
    import numpy

    tokenizer, session = _load()
    wanted = {i.name for i in session.get_inputs()}
    scores = []
    for start in range(0, len(texts), BATCH_SIZE):
        encoded = tokenizer.encode_batch([(question, t) for t in texts[start:start + BATCH_SIZE]])
        inputs = {
            "input_ids": [e.ids for e in encoded],
            "attention_mask": [e.attention_mask for e in encoded],
            "token_type_ids": [e.type_ids for e in encoded],
        }
        feed = {k: numpy.array(v, dtype=numpy.int64) for k, v in inputs.items() if k in wanted}
        scores.extend(float(row[0]) for row in session.run(None, feed)[0])
    return scores
