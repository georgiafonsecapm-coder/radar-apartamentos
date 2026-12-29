"""Gera imoveis/mobilia_vetores.json (as frases de imoveis/mobilia.py já convertidas em vetores pelo SigLIP).

Roda no GitHub Actions ("Sondagem dos sites", modulo scripts.gera_mobilia_vetores): só imprime o arquivo em base64. Rode de novo
se mudar as frases ou o modelo."""
import base64
import hashlib
import json
import subprocess
import sys

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "onnxruntime", "tokenizers<1", "numpy"], check=True)
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from imoveis.http import Http
from imoveis.mobilia import CLASSES, QUALITY, REPO

http = Http(0, 0)
rev = http.get(f"https://huggingface.co/api/models/{REPO}").json()["sha"]
get = lambda n: http.get(f"https://huggingface.co/{REPO}/resolve/{rev}/{n}", timeout=300).content
sess = ort.InferenceSession(get("onnx/text_model.onnx"), providers=["CPUExecutionProvider"])
tok = Tokenizer.from_str(get("tokenizer.json").decode())
vision = get("onnx/vision_model.onnx")


def emb(p):
    ids = (tok.encode(p.lower()).ids + [1] * 64)[:64]
    out = {o.name: x for o, x in zip(sess.get_outputs(), sess.run(None, {"input_ids": np.array([ids], dtype=np.int64)}))}
    e = out.get("text_embeds", out.get("pooler_output"))[0]
    return [round(float(x), 5) for x in e / np.linalg.norm(e)]


data = {"modelo": REPO, "revisao": rev, "arquivo": "onnx/vision_model.onnx", "sha256": hashlib.sha256(vision).hexdigest(),
        "classes": [[g, p, emb(p)] for g, ps in CLASSES.items() for p in ps], "qualidade": [emb(p) for p in QUALITY]}
print("MODELO", rev, data["sha256"], len(vision))
print("VETORES " + base64.b64encode(json.dumps(data, separators=(",", ":")).encode()).decode())
