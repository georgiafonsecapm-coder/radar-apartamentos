"""Sondagem (só imprime): como os portais informam "mobiliado" e onde o QuintoAndar situa a Vila Olímpia."""
import collections
import re

from imoveis import details
from imoveis.common import Config, norm
from imoveis.http import Http
from imoveis.sources import grupozap as gz, quintoandar as qa

cfg = Config.load()
http = Http(0.6, 1.2)
PAT = re.compile(r"FURNI|MOBIL|PLANEJ|PLANNED", re.I)
NB = "Vila Olímpia"

for src in ("zap", "vivareal"):
    site = gz.SITES[src]
    headers = {"x-domain": site["domain"], "Origin": site["site"], "Referer": site["site"] + "/", "Accept": "application/json"}
    for biz in ("aluguel", "venda"):
        am, labels, n, total, urls = collections.Counter(), collections.Counter(), 0, None, []
        for off in range(0, 120, 24):
            try:
                data = gz._get_page(http, src, lambda r, s, o: gz._api_params(cfg, biz, NB, off, r, s, o), headers)
            except Exception as e:
                print(f"[{src} {biz}] ERRO", e); break
            total = data["search"].get("totalCount")
            for it in data["search"]["result"]["listings"] or []:
                l = it.get("listing", it); n += 1
                codes = set(l.get("amenities") or [])
                am.update(codes); labels[(l.get("address") or {}).get("neighborhood")] += 1
                p = gz.parse_listing(it, src, biz)
                if p and src == "zap" and len(urls) < 12:
                    urls.append((p, "FURNISHED" in codes))
        print(f"[{src} {biz} {NB}] total={total} lidos={n} rótulos={labels.most_common(5)}")
        print("  relevantes:", sorted((k, v) for k, v in am.items() if PAT.search(k)))
        for p, furn in urls:
            t = details.fetch_description(http, p) or ""
            print(f"  desc {len(t)} FURNISHED={furn}:", [t[max(0, m.start() - 40):m.end() + 40].replace("\n", " ")
                                                    for m in list(re.finditer(r"mob[ií]l", t, re.I))[:3]])

hdr = {"Origin": qa.SITE, "Referer": qa.SITE + "/", "Content-Type": "application/json"}
vp = {"north": -23.580, "south": -23.612, "east": -46.664, "west": -46.702}
for biz in ("aluguel", "venda"):
    for extra in (["isFurnished"], ["furnished"], []):
        am, ins, labels, n, pts, total, vals = collections.Counter(), collections.Counter(), collections.Counter(), 0, [], None, collections.Counter()
        for off in range(0, 1200, qa.PAGE_SIZE):
            body = qa._body(cfg, biz, off, qa.PAGE_SIZE, NB, vp)
            body["fields"] = qa.FIELDS + extra
            r = http.post(qa.API, json=body, headers=hdr)
            if r.status_code != 200:
                print(f"[quintoandar {biz} {extra}] HTTP {r.status_code} offset={off}: {r.text[:200]}"); break
            hh = r.json().get("hits") or {}
            total = hh.get("total")
            hits = hh.get("hits") or []
            for h in hits:
                s = h.get("_source", h); n += 1
                am.update(set(s.get("amenities") or [])); ins.update(set(s.get("installations") or []))
                for e in extra:
                    vals[(e, str(s.get(e)))] += 1
                nb = s.get("neighbourhood") or s.get("regionName")
                labels[nb] += 1
                loc = s.get("location") or {}
                if norm(nb) == norm(NB) and loc.get("lat"):
                    pts.append((loc["lat"], loc.get("lon")))
            if not hits or (extra and off >= 60):
                break
        print(f"[quintoandar {biz} extra={extra}] lidos={n} total={total} rótulos={labels.most_common(8)} valores={dict(vals)}")
        if not extra:
            print("  amenities:", am.most_common(60))
            print("  relevantes:", [(k, v) for c in (am, ins) for k, v in c.items() if PAT.search(k)])
            if pts:
                la, lo = sorted(p[0] for p in pts), sorted(p[1] for p in pts)
                q = lambda v, f: v[int((len(v) - 1) * f)]
                print(f"  {NB}: n={len(pts)} lat {la[0]}..{la[-1]} (1%-99% {q(la, .01)}..{q(la, .99)}) lon {lo[0]}..{lo[-1]} (1%-99% {q(lo, .01)}..{q(lo, .99)})")
