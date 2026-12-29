"""Mobília vista nas fotos dos anúncios, com um modelo aberto (SigLIP) que roda de graça na própria coleta, em CPU.

Os portais quase não informam "mobiliado". Teste de 29/12/2026 com 28 anúncios conferidos a olho: dos 18 com móveis nas fotos, os
dados do portal apontavam 5 e as fotos, 14; nenhum dos demais foi dado como mobiliado. Foto com móveis não garante que eles ficam no
imóvel (morador atual, decoração virtual): o texto dos avisos pede para confirmar. A nota de qualidade é só um palpite.

As frases abaixo já estão convertidas em vetores (mobilia_vetores.json, gerado por scripts/gera_mobilia_vetores.py); aqui só roda a
parte de imagem. Cada anúncio é analisado uma vez; o resultado fica em data/mobilia.json.
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import ROOT, Listing

REPO = "Xenova/siglip-base-patch16-224"
CLASSES = {   # o que a foto mostra -> frases comparadas com ela
    "mobiliado": ["a furnished living room with a sofa and a rug", "a furnished bedroom with a bed",
                  "a furnished dining room with a table and chairs", "a home office with a desk and a chair"],
    "vazio": ["an empty unfurnished living room with bare floor", "an empty unfurnished room with bare walls",
              "an empty bedroom with only built-in wardrobes", "an empty hallway of an apartment"],
    "cozinha/banheiro": ["a kitchen with cabinets", "a bathroom", "a laundry room"],
    "outros": ["a building facade", "a swimming pool", "a gym", "a building lobby or party room", "a floor plan", "a city skyline view",
               "a playground", "a parking garage", "an empty balcony", "a real estate company logo"],
}
QUALITY = ["an elegant luxury interior with new high-end designer furniture", "a simple room with old worn cheap furniture"]
VECTORS = Path(__file__).with_name("mobilia_vetores.json")
CACHE = ROOT / "data" / "mobilia.json"
MAX_PHOTOS = 12
MIN_FURNISHED, MIN_EMPTY = 2, 3   # fotos necessárias para dizer "mobiliado" e (sem nenhuma com móveis) "vazio"
GOOD = 0.03                       # diferença média entre as duas frases de QUALITY para "aparenta ser boa"
SIZE = 224


def pick(urls: list[str], n: int = MAX_PHOTOS) -> list[str]:
    """Até n fotos espalhadas pelo anúncio (as primeiras costumam repetir a sala ou a fachada)."""
    return [urls[i * len(urls) // n] for i in range(n)] if len(urls) > n else list(urls)


def unit(key: str) -> str:
    """Chave do resultado: o mesmo anúncio à venda e para alugar, ou no ZAP e no Viva Real, tem as mesmas fotos."""
    source, _, lid = key.split(":", 2)
    return f"{'zap' if source == 'vivareal' else source}:{lid}"


def judge(kinds: list[str], quality: list[float]) -> dict:
    """Resumo do anúncio a partir do que cada foto mostra: {"r": mobiliado | vazio | incerto, "boa": bool}."""
    good = [q for k, q in zip(kinds, quality) if k == "mobiliado"]
    if len(good) >= MIN_FURNISHED:
        return {"r": "mobiliado", "boa": sum(good) / len(good) >= GOOD}
    return {"r": "vazio" if not good and kinds.count("vazio") >= MIN_EMPTY else "incerto"}


class Vision:
    """Modelo de imagem (baixado do Hugging Face numa revisão fixa e conferido pelo sha256)."""

    def __init__(self, http):
        import numpy as np
        import onnxruntime as ort
        self.np = np
        v = json.loads(VECTORS.read_text())
        r = http.get(f"https://huggingface.co/{v['modelo']}/resolve/{v['revisao']}/{v['arquivo']}", timeout=180)
        if r.status_code != 200 or hashlib.sha256(r.content).hexdigest() != v["sha256"]:
            raise RuntimeError(f"modelo de imagem indisponível ou alterado (HTTP {r.status_code}, {len(r.content)} bytes)")
        self.sess = ort.InferenceSession(r.content, providers=["CPUExecutionProvider"])
        self.owner = [c[0] for c in v["classes"]]
        self.T = np.array([c[2] for c in v["classes"]], dtype=np.float32)
        self.Q = np.array(v["qualidade"], dtype=np.float32)

    def __call__(self, images: list) -> dict:
        np = self.np
        x = np.stack([np.asarray(i.resize((SIZE, SIZE), 3), dtype=np.float32) / 127.5 - 1 for i in images]).transpose(0, 3, 1, 2)
        out = {o.name: y for o, y in zip(self.sess.get_outputs(), self.sess.run(None, {"pixel_values": x}))}
        e = out.get("image_embeds", out.get("pooler_output"))
        e = e / np.linalg.norm(e, axis=1, keepdims=True)
        q = e @ self.Q.T
        return judge([self.owner[i] for i in (e @ self.T.T).argmax(1)], [float(a - b) for a, b in q])


class Analyzer:
    """Analisa anúncios dentro de um limite de tempo. Qualquer falha só deixa anúncios sem análise: a coleta segue."""

    def __init__(self, http, cache: dict | None = None):
        self.http, self.vision, self.broken = http, None, False
        self.cache = cache if cache is not None else self._load()

    @staticmethod
    def _load() -> dict:
        try:
            return json.loads(CACHE.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _photo(self, url: str):
        from PIL import Image
        try:
            r = self.http.get(url, retries=1, timeout=12)
            return Image.open(io.BytesIO(r.content)).convert("RGB") if r.status_code == 200 else None
        except Exception:
            return None

    def run(self, listings: list[Listing], budget_s: float) -> int:
        """Analisa, na ordem dada, os que ainda não têm resultado; devolve quantos foram analisados."""
        t0, n, tried = time.time(), 0, set()
        todo = [l for l in listings if l.photos and unit(l.key) not in self.cache]
        if not todo or self.broken:
            return 0
        try:
            self.vision = self.vision or Vision(self.http)
            with ThreadPoolExecutor(8) as ex:
                for l in todo:
                    if time.time() - t0 > budget_s:
                        break
                    if unit(l.key) in tried:
                        continue
                    tried.add(unit(l.key))
                    images = [i for i in ex.map(self._photo, l.photos) if i]
                    if len(images) * 2 < len(l.photos):   # download falhou: tenta de novo na próxima coleta
                        continue
                    self.cache[unit(l.key)] = self.vision(images)
                    n += 1
        except Exception as e:
            self.broken = True
            print(f"[aviso] fotos: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
        print(f"fotos: {n} anúncios analisados em {time.time() - t0:.0f}s; {len({unit(l.key) for l in todo} - set(self.cache))} na fila")
        return n

    def apply(self, listings: list[Listing]) -> None:
        for l in listings:
            r = self.cache.get(unit(l.key)) or {}
            l.photo_furnished = r.get("r") if r.get("r") in ("mobiliado", "vazio") else None
            l.photo_good = True if r.get("boa") else None

    def save(self, keys) -> None:
        """Guarda só os anúncios que o monitor ainda lembra."""
        keep = {unit(k) for k in keys}
        CACHE.write_text(json.dumps({k: v for k, v in sorted(self.cache.items()) if k in keep}, ensure_ascii=False, indent=0))
