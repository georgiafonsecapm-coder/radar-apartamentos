"""Sondagem (só imprime): os portais entregam as fotos dos anúncios ao robô? (campos, quantidade, download e tamanho)"""
import json

from imoveis.common import Config
from imoveis.http import Http
from imoveis.sources import grupozap as gz, quintoandar as qa

cfg = Config.load()
http = Http(0.4, 0.8)


def get(url):
    try:
        r = http.get(url, retries=1, timeout=15)
        return f"HTTP {r.status_code} {r.headers.get('content-type')} {len(r.content)} bytes magic={r.content[:12]!r}"
    except Exception as e:
        return f"ERRO {e}"


for src in ("zap", "vivareal"):
    site = gz.SITES[src]
    hdr = {"x-domain": site["domain"], "Origin": site["site"], "Referer": site["site"] + "/", "Accept": "application/json"}
    data = gz._get_page(http, src, lambda r, s, o: gz._api_params(cfg, "aluguel", "Itaim Bibi", 0, r, s, o), hdr)
    items = data["search"]["result"]["listings"]
    print(f"[{src}] item: {sorted(items[0])} | listing: {sorted(items[0].get('listing', {}))}")
    counts = []
    for i, it in enumerate(items):
        ms = it.get("medias") or it.get("listing", {}).get("medias") or it.get("listing", {}).get("images") or []
        counts.append(len(ms))
        if i < 2:
            print("  exemplo:", json.dumps(ms[:2], ensure_ascii=False)[:700])
    print("  fotos por anúncio:", counts)
    ms = items[0].get("medias") or items[0].get("listing", {}).get("medias") or []
    for m in ms[:2]:
        u = m.get("url") if isinstance(m, dict) else m
        for f in ({"action": "fit-in", "width": 870, "height": 707}, {"action": "crop", "width": 614, "height": 297}):
            v = u.replace("{description}", "foto")
            for k, x in f.items():
                v = v.replace("{" + k + "}", str(x))
            print("  baixar:", v[:200], "->", get(v))

hdr = {"Origin": qa.SITE, "Referer": qa.SITE + "/", "Content-Type": "application/json"}
extra = ["coverImage", "imageList", "imageCaptionList", "photos", "photoTitles", "images"]
body = qa._body(cfg, "aluguel", 0, 10, "Itaim Bibi")
body["fields"] = qa.FIELDS + extra
body["context"]["numPhotos"] = 12
r = http.post(qa.API, json=body, headers=hdr)
print("[quintoandar]", r.status_code, r.text[:200] if r.status_code != 200 else "")
if r.status_code == 200:
    for h in r.json()["hits"]["hits"][:5]:
        s = h["_source"]
        print("  ", {k: (len(s[k]) if isinstance(s[k], list) else s[k]) for k in extra if s.get(k)}, json.dumps((s.get("imageList") or s.get("photos") or [])[:2])[:300],
              json.dumps(s.get("imageCaptionList"), ensure_ascii=False)[:300])
        name = (s.get("imageList") or [s.get("coverImage")])[0]
        if isinstance(name, str):
            for base in ("https://www.quintoandar.com.br/img/med/", "https://www.quintoandar.com.br/img/xlg/"):
                print("   baixar:", base + name, "->", get(base + name))
