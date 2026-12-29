"""Sondagem (só imprime): a marca isFurnished do QuintoAndar corresponde a móveis de verdade? (Vila Olímpia)"""
import collections

from imoveis.common import Config
from imoveis.http import Http
from imoveis.sources import quintoandar as qa

cfg = Config.load()
http = Http(0.5, 1.0)
hdr = {"Origin": qa.SITE, "Referer": qa.SITE + "/", "Content-Type": "application/json"}
for biz in ("aluguel", "venda"):
    c, ex, total = collections.Counter(), {}, None
    for off in range(0, 360, qa.PAGE_SIZE):
        body = qa._body(cfg, biz, off, qa.PAGE_SIZE, "Vila Olímpia")
        body["fields"] = qa.FIELDS + ["isFurnished"]
        r = http.post(qa.API, json=body, headers=hdr)
        if r.status_code != 200:
            print(biz, off, r.status_code, r.text[:200]); break
        hh = r.json()["hits"]; total = hh["total"]
        for h in hh["hits"]:
            s = h["_source"]; am = set(s.get("amenities") or [])
            k = (s.get("isFurnished"), "SOFA" in am, "CAMA_DE_CASAL" in am, "MESAS_E_CADEIRAS_DE_JANTAR" in am)
            c[k] += 1; ex.setdefault(k, h.get("_id") or s.get("id"))
        if not hh["hits"]:
            break
    print(f"[{biz}] total={total} (isFurnished, sofá, cama, mesa):")
    for k, v in c.most_common():
        print("  ", k, v, "ex.:", ex[k])
