"""Sondagem (só imprime): confere a análise de fotos como ela roda na coleta (coletores, modelo e tempo por anúncio)."""
import subprocess
import sys
import time

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], check=True)
from imoveis import mobilia
from imoveis.common import Config
from imoveis.http import Http
from imoveis.sources import grupozap, quintoandar

cfg = Config.load()
cfg.neighborhoods = ["Vila Olímpia"]
grupozap.MAX_RESULTS.update(zap=48, vivareal=24)
http, t0 = Http(0.3, 0.6), time.time()
groups = {s: [l for l in f() if cfg.matches(l)] for s, f in {
    "zap": lambda: grupozap.fetch(http, cfg, "zap"), "vivareal": lambda: grupozap.fetch(http, cfg, "vivareal"),
    "quintoandar": lambda: quintoandar.fetch(http, cfg)}.items()}
for s, ls in groups.items():
    print(f"[{s}] {len(ls)} anúncios, {sum(bool(l.photos) for l in ls)} com fotos, {sum(len(l.photos) for l in ls)} fotos, {time.time() - t0:.0f}s")
a = mobilia.Analyzer(Http(0, 0), {})
CHECK = set("895882239 895911533 895953824 895415160 893926457 893675078 893228906 895196528 895950947 895141991 895923774 895941210 895934943 895934930".split())
known = [l for l in groups["quintoandar"] if l.id in CHECK]
pick = known + groups["zap"][:12] + groups["vivareal"][:6] + groups["quintoandar"][:12]
a.run(pick, 120)
a.apply(pick)
for l in dict.fromkeys(l.key for l in pick):
    l = next(x for x in pick if x.key == l)
    print("RES", l.key, "conferido" if l.id in CHECK else "", l.furnished, a.cache.get(mobilia.unit(l.key)), l.url)
