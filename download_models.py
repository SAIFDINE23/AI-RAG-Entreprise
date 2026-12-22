"""Télécharge le modèle de reclassement (appelé par le Dockerfile)."""
import sys

from huggingface_hub import hf_hub_download

REPO = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
REVISION = "1427fd652930e4ba29e8149678df786c240d8825"
FILES = ("onnx/model_quint8_avx2.onnx", "tokenizer.json")

for name in FILES:
    hf_hub_download(REPO, name, revision=REVISION, local_dir=sys.argv[1])
