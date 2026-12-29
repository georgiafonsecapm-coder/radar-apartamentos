"""Sondagem (só imprime): modelos abertos (CLIP/SigLIP, em CPU) distinguem apartamento mobiliado de vazio pelas fotos?

Imprime a nota de cada foto e uma folha de miniaturas por anúncio (base64), para conferência a olho."""
import base64
import concurrent.futures as cf
import io
import json
import subprocess
import sys
import time

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "onnxruntime", "tokenizers<1", "pillow", "numpy"], check=True)
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageDraw
from tokenizers import Tokenizer

from imoveis.common import Config
from imoveis.http import Http
from imoveis.sources import grupozap as gz, quintoandar as qa

N_PHOTOS, PER_GROUP = 12, 6
CLASSES = {   # grupo -> frases
    "mobiliado": ["a furnished living room with a sofa and a rug", "a furnished bedroom with a bed", "a furnished dining room with a table and chairs",
                  "a home office with a desk and a chair"],
    "vazio": ["an empty unfurnished living room with bare floor", "an empty unfurnished room with bare walls", "an empty bedroom with only built-in wardrobes",
              "an empty hallway of an apartment"],
    "cozinha/banheiro": ["a kitchen with cabinets", "a bathroom", "a laundry room"],
    "outros": ["a building facade", "a swimming pool", "a gym", "a building lobby or party room", "a floor plan", "a city skyline view",
               "a playground", "a parking garage", "an empty balcony", "a real estate company logo"],
}
QUAL = ["an elegant luxury interior with new high-end designer furniture", "a simple room with old worn cheap furniture"]
MODELS = {
    "clip-b32": ("Xenova/clip-vit-base-patch32", "onnx/vision_model.onnx", "onnx/text_model.onnx", 224, "clip"),
    "clip-l14q": ("Xenova/clip-vit-large-patch14", "onnx/vision_model_quantized.onnx", "onnx/text_model_quantized.onnx", 224, "clip"),
    "siglip-b": ("Xenova/siglip-base-patch16-224", "onnx/vision_model.onnx", "onnx/text_model.onnx", 224, "siglip"),
}
http = Http(0, 0)


def download(repo, name):
    r = http.get(f"https://huggingface.co/{repo}/resolve/main/{name}", timeout=300)
    if r.status_code != 200:
        raise RuntimeError(f"{repo}/{name}: HTTP {r.status_code}")
    return r.content


class Model:
    def __init__(self, repo, vision, text, size, kind):
        self.size, self.kind = size, kind
        with cf.ThreadPoolExecutor(3) as ex:
            v, t, tok = ex.map(lambda n: download(repo, n), (vision, text, "tokenizer.json"))
        self.mb = len(v) / 1e6
        self.v, self.t = (ort.InferenceSession(x, providers=["CPUExecutionProvider"]) for x in (v, t))
        self.tok = Tokenizer.from_str(tok.decode())

    @staticmethod
    def _emb(sess, feed, name):
        out = {o.name: x for o, x in zip(sess.get_outputs(), sess.run(None, feed))}
        e = out.get(name, out.get("pooler_output"))
        return e / np.linalg.norm(e, axis=-1, keepdims=True)

    def texts(self, phrases):
        rows = []
        for p in phrases:
            ids = self.tok.encode(p if self.kind == "clip" else p.lower()).ids
            if self.kind == "siglip":
                ids = (ids + [1] * 64)[:64]
            feed = {"input_ids": np.array([ids], dtype=np.int64)}
            if any(i.name == "attention_mask" for i in self.t.get_inputs()):
                feed["attention_mask"] = np.ones_like(feed["input_ids"])
            rows.append(self._emb(self.t, feed, "text_embeds")[0])
        return np.stack(rows)

    def images(self, ims):
        mean, std = ((0.48145466, 0.4578275, 0.40821073), (0.26862954, 0.26130258, 0.27577711)) if self.kind == "clip" else ((.5,) * 3, (.5,) * 3)
        # A foto inteira, sem cortar as laterais (sala com sofá no canto)
        x = np.stack([(np.asarray(i.resize((self.size, self.size), Image.BICUBIC), dtype=np.float32) / 255 - mean) / std for i in ims])
        return self._emb(self.v, {"pixel_values": x.transpose(0, 3, 1, 2).astype(np.float32)}, "image_embeds")


def sample():
    cfg, out, seen = Config.load(), [], set()
    slow = Http(0.3, 0.6)
    site = gz.SITES["zap"]
    hdr = {"x-domain": site["domain"], "Origin": site["site"], "Referer": site["site"] + "/", "Accept": "application/json"}
    for biz in ("aluguel", "venda"):
        for nb in ("Vila Olímpia", "Itaim Bibi"):
            its, got = [], 0
            for off in (0, 24, 48):
                its += gz._get_page(slow, "zap", lambda r, s, o: gz._api_params(cfg, biz, nb, off, r, s, o), hdr)["search"]["result"]["listings"]
            for it in its:
                l = gz.parse_listing(it, "zap", biz)
                ms = [m["url"].replace("{description}", "foto").replace("{action}", "fit-in").replace("{width}", "870").replace("{height}", "707")
                      for m in it.get("medias") or [] if m.get("type") == "IMAGE"]
                if l and len(ms) >= 6 and got < 4 and (l.address, l.area) not in seen:
                    seen.add((l.address, l.area))
                    got += 1
                    out.append((l, l.furnished, ms))
        body = qa._body(cfg, biz, 0, 30, "Vila Olímpia")
        body["fields"] = qa.FIELDS + ["imageList"]
        body["context"]["numPhotos"] = 20
        hits = slow.post(qa.API, json=body, headers={"Origin": qa.SITE, "Referer": qa.SITE + "/", "Content-Type": "application/json"}).json()["hits"]["hits"]
        got = 0
        for h in hits:
            l = qa.parse_house(h["_source"], biz)
            if l and l.id not in seen and got < PER_GROUP + 1:
                seen.add(l.id); got += 1
                out.append((l, l.furnished, ["https://www.quintoandar.com.br/img/xlg/" + n for n in h["_source"].get("imageList") or []]))
    return out


def photo(u):
    try:
        r = http.get(u, retries=1, timeout=15)
        return Image.open(io.BytesIO(r.content)).convert("RGB") if r.status_code == 200 else None
    except Exception:
        return None


t0 = time.time()
items = sample()
with cf.ThreadPoolExecutor(8) as ex:
    # espalha pelo anúncio inteiro: as primeiras fotos costumam ser só da sala ou da fachada
    pick = [[ms[int(i * len(ms) / min(len(ms), N_PHOTOS))] for i in range(min(len(ms), N_PHOTOS))] for _, _, ms in items]
    flat = list(ex.map(photo, [u for p in pick for u in p]))
photos, k = [], 0
for p in pick:
    photos.append([i for i in flat[k:k + len(p)] if i]); k += len(p)
print(f"[fotos] {len(items)} anúncios, {sum(map(len, photos))} fotos em {time.time() - t0:.0f}s", flush=True)

phrases = [p for ps in CLASSES.values() for p in ps]
owner = [g for g, ps in CLASSES.items() for _ in ps]
res = [{} for _ in items]
for name, spec in MODELS.items():
    try:
        t0 = time.time(); m = Model(*spec); load = time.time() - t0
        T, Q = m.texts(phrases), m.texts(QUAL)
        t0 = time.time()
        for i, ims in enumerate(photos):
            if not ims:
                continue
            E = m.images(ims)
            best = (E @ T.T).argmax(1)
            res[i][name] = {"foto": [owner[b][0] for b in best], "qual": [round(float(x), 3) for x in (E @ Q[0] - E @ Q[1])]}
        print(f"[{name}] {m.mb:.0f} MB, carga {load:.0f}s, {1000 * (time.time() - t0) / sum(map(len, photos)):.0f} ms/foto", flush=True)
        del m
    except Exception as e:
        print(f"[{name}] ERRO {type(e).__name__}: {str(e)[:300]}", flush=True)

for i, ((l, flag, ms), ims) in enumerate(zip(items, photos)):
    W, H = 200, 150
    sheet = Image.new("RGB", (W * 4, H * 3), "white")
    for j, im in enumerate(ims):
        t = im.copy(); t.thumbnail((W, H)); sheet.paste(t, (W * (j % 4), H * (j // 4)))
        ImageDraw.Draw(sheet).text((W * (j % 4) + 3, H * (j // 4) + 3), str(j), fill="red")
    b = io.BytesIO(); sheet.save(b, "JPEG", quality=55)
    print("ITEM", json.dumps({"i": i, "src": l.source, "biz": l.business, "url": l.url, "tag": flag, "n": len(ims), "res": res[i]}))
    print(f"SHEET {i} " + base64.b64encode(b.getvalue()).decode(), flush=True)
