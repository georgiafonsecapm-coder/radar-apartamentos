"""Mobília vista nas fotos: regra de decisão, fila, textos dos avisos e dados do painel."""
import io
import json

import pytest

from imoveis import dashboard, details, mobilia
from imoveis.common import Config, Listing
from imoveis.sources import grupozap, quintoandar

L = lambda i="1", source="zap", business="aluguel", **k: Listing(source, i, "u" + i, business, neighborhood="Vila Olímpia", area=150, price=9000, **k)


def test_judge_needs_two_furnished_photos():
    j = mobilia.judge
    assert j(["mobiliado"] * 2 + ["outros"], [.05, .03, -1]) == {"r": "mobiliado", "boa": True}
    assert j(["mobiliado"] * 2 + ["vazio"] * 5, [.01] * 7) == {"r": "mobiliado", "boa": False}
    assert j(["mobiliado"] + ["vazio"] * 5, [0] * 6)["r"] == "incerto"      # um móvel solto não decide
    assert j(["vazio"] * 3, [0] * 3)["r"] == "vazio"
    assert j(["vazio"] * 2 + ["outros"] * 9, [0] * 11)["r"] == "incerto"    # só fotos do prédio: não dá para dizer
    assert j([], [])["r"] == "incerto"


def test_photo_urls_from_portals_and_not_saved():
    item = {"listing": {"id": "1", "unitTypes": ["APARTMENT"], "usableAreas": [150],
                        "pricingInfos": [{"businessType": "RENTAL", "price": "10000"}], "address": {"neighborhood": "Vila Olímpia"}},
            "medias": [{"type": "VIDEO", "url": "v"}] + [{"type": "IMAGE", "url": f"https://x/{{action}}/{{width}}x{{height}}/{i}/{{description}}.jpg"} for i in range(30)]}
    z = grupozap.parse_listing(item, "zap", "aluguel")
    assert len(z.photos) == mobilia.MAX_PHOTOS and z.photos[0] == "https://x/fit-in/870x707/0/foto.jpg" and "/27/" in z.photos[-1]
    q = quintoandar.parse_house({"id": 7, "area": 150, "type": "Apartamento", "rentPrice": 9000, "forRent": True, "imageList": ["a.jpg"]}, "aluguel")
    assert q.photos == ["https://www.quintoandar.com.br/img/xlg/a.jpg"]
    assert "photos" not in z.to_dict() and Listing(**z.to_dict()).photos == []


class FakeHttp:
    def __init__(self, bad=()):
        self.bad, self.calls = bad, []

    def get(self, url, **kw):
        from PIL import Image
        self.calls.append(url)
        b = io.BytesIO()
        Image.new("RGB", (8, 8)).save(b, "PNG")
        return type("R", (), {"status_code": 404 if url in self.bad else 200, "content": b.getvalue()})()


def test_analyzer_queue_cache_and_failures(monkeypatch):
    monkeypatch.setattr(mobilia, "Vision", lambda http: lambda images: {"r": "mobiliado", "boa": True})
    http = FakeHttp(bad=("quebrada",))
    a = mobilia.Analyzer(http)
    sale, rent, viva = L(business="venda", photos=["a"]), L(photos=["a"]), L(source="vivareal", photos=["a"])
    broken, none = L("2", photos=["quebrada"]), L("3")
    everyone = [sale, rent, viva, broken, none]
    assert a.run(everyone, 60) == 1 and http.calls.count("a") == 1          # mesmas fotos: uma análise só
    a.apply(everyone)
    assert [x.photo_furnished for x in everyone] == ["mobiliado"] * 3 + [None] * 2
    assert a.run([L("9", photos=["a"])], 0) == 0                            # sem tempo: fica para a próxima
    a.save([sale.key])
    assert json.loads(mobilia.CACHE.read_text()) == {"zap:1": {"r": "mobiliado", "boa": True}}
    a.save([])
    assert json.loads(mobilia.CACHE.read_text()) == {}                      # anúncio esquecido sai do arquivo


def test_model_failure_does_not_stop_the_run(monkeypatch):
    def boom(http):
        raise RuntimeError("sem modelo")
    monkeypatch.setattr(mobilia, "Vision", boom)
    a, l = mobilia.Analyzer(FakeHttp()), L(photos=["a"])
    assert a.run([l], 60) == 0 and a.broken
    a.apply([l])
    assert l.photo_furnished is None


def test_vectors_match_phrases():
    v = json.loads(mobilia.VECTORS.read_text())
    assert [(g, p) for g, p, _ in v["classes"]] == [(g, p) for g, ps in mobilia.CLASSES.items() for p in ps]
    assert v["modelo"] == mobilia.REPO and len(v["sha256"]) == 64 and len(v["qualidade"]) == 2


@pytest.mark.parametrize("kw,text,want", [
    ({"furnished": True}, None, "mobiliado"),
    ({"photo_furnished": "mobiliado"}, None, "fotos com mobília, confirmar com o corretor se fica"),
    ({"photo_furnished": "mobiliado", "photo_good": True}, None, "fotos com mobília que aparenta ser boa, confirmar com o corretor se fica"),
    ({"furnished": True, "photo_furnished": "mobiliado"}, None, "mobiliado (fotos mostram mobília)"),
    ({"photo_furnished": "mobiliado"}, "Finamente mobiliado", "mobiliado (fotos mostram mobília; anúncio cita mobília ou projeto de bom padrão)"),
    ({"furnished": True, "photo_furnished": "vazio"}, "Mobiliado", None),
    ({"photo_furnished": "vazio"}, None, None),
])
def test_furnished_text(kw, text, want):
    assert details.furnished(L(**kw), text) == want


def test_dashboard_merges_copies_and_accents(tmp_path, monkeypatch):
    for n in ("CATALOG", "HISTORY", "OUTPUT"):
        monkeypatch.setattr(dashboard, n, tmp_path / f"{n}.json")
    mobilia.CACHE.write_text('{"quintoandar:2": {"r": "mobiliado", "boa": true}}')
    a, b = L(address="Rua X, 1", furnished=True), L("2", source="quintoandar", address="Rua X, 1", photo_furnished="mobiliado", photo_good=True)
    c = L("3", address="Rua Y")
    b.neighborhood = c.neighborhood = "Vila Olimpia"
    ts = "2026-12-29T12:00:00+00:00"
    state = {"seen": {l.key: {"first_seen": ts, "last_seen": ts, "price": 9000} for l in (a, b, c)}, "failures": {}, "last_ok": {"zap": ts, "quintoandar": ts}}
    data = dashboard.build(Config(neighborhoods=["Vila Olímpia"]), state, {"zap": [a, c], "quintoandar": [b]}, {})
    assert {r["neighborhood"] for r in data["listings"]} == {"Vila Olímpia"}
    r, other = sorted(data["listings"], key=lambda r: r["address"])
    assert r["also"] and r["furnished"] and r["photo_furnished"] == "mobiliado" and r["photo_good"] and r["photo_checked"]
    assert not other["photo_checked"] and "photos" not in other


def test_only_furnished_rent_alerts(tmp_path, monkeypatch):
    """so_mobiliados: [aluguel]: aluguel vazio, em dúvida ou sem fotos não avisa (novo, queda); fotos ainda não vistas esperam a
    próxima coleta; compra segue avisando tudo."""
    from datetime import datetime, timezone
    from imoveis import __main__ as app, dashboard, details
    from imoveis.common import Config, Listing
    cfg = Config(neighborhoods=["Itaim Bibi"], max_rent=30_000, max_sale=3_000_000, immediate=("aluguel",), digest=("venda",),
                 digest_hour=8, highlight=True, highlight_kinds=("mobiliado",), furnished_only=("aluguel",), price_drop_pct=5)
    for name in ("STATE", "CURRENT", "REPORT"):
        monkeypatch.setattr(app, name, tmp_path / name)
    for name in ("CATALOG", "HISTORY", "OUTPUT"):
        monkeypatch.setattr(dashboard, name, tmp_path / name)
    monkeypatch.setattr(app.Config, "load", classmethod(lambda c: cfg))
    monkeypatch.setattr(details, "fetch_description", lambda http, l: "Lindo, mobiliado" if l.id.endswith("texto") else None)
    monkeypatch.setattr(app.mobilia.Analyzer, "run", lambda self, ls, s: 0)
    cache = {f"zap:{b}{k}": {"r": r} for b in "av" for k, r in
             {"mob": "mobiliado", "vazio": "vazio", "duvida": "incerto", "texto": "incerto", "cai_vazio": "vazio", "cai_mob": "mobiliado"}.items()}
    monkeypatch.setattr(app.mobilia.Analyzer, "_load", staticmethod(lambda: dict(cache)))
    clock = {"t": datetime(2026, 12, 29, 15, tzinfo=app.SP)}
    monkeypatch.setattr(app, "now_sp", lambda: clock["t"])
    monkeypatch.setattr(app, "now", lambda: clock["t"].astimezone(timezone.utc).isoformat(timespec="seconds"))
    sent = []
    monkeypatch.setattr(app.Notifier, "send", lambda self, subj, items, footer="": sent.append(subj + "\n" + "\n".join(t for t, _ in items)))
    names = ["mob", "vazio", "duvida", "texto", "semfoto", "espera"]

    def L(b, k, f=1.0):
        rent = b == "a"
        price = (10_000 if rent else 2_000_000) + 10 * len(k)
        return Listing("zap", b + k, f"https://z/{b}{k}#", "aluguel" if rent else "venda", neighborhood="Itaim Bibi", address=f"Rua {b}{k} 1",
                       area=150, price=price * f, total_monthly=price * f if rent else None, bedrooms=3, photos=["x"] if k == "espera" else [])
    base = [L(b, k) for b in "av" for k in ("cai_vazio", "cai_mob")]
    later = [L(b, k, 0.8) for b in "av" for k in ("cai_vazio", "cai_mob")] + [L(b, k) for b in "av" for k in names]
    batches = iter([{"zap": base}] + [{"zap": later}] * 4)
    monkeypatch.setattr(app, "collect", lambda c, s: (next(batches), {}))
    found = lambda b: {k for k in names + ["cai_vazio", "cai_mob"] if f"https://z/{b}{k}#" in "\n".join(sent)}
    app.run(); sent.clear(); app.run()
    assert found("a") == {"mob", "texto", "cai_mob"}
    sent.clear(); app.run()
    assert not sent
    cache["zap:aespera"] = {"r": "mobiliado"}          # fotos vistas depois: avisa, uma vez
    app.run()
    assert found("a") == {"espera"}
    sent.clear(); clock["t"] = datetime(2026, 12, 30, 8, 20, tzinfo=app.SP); app.run()
    assert found("a") == set() and found("v") == {*names, "cai_vazio", "cai_mob"}   # resumo de compra: sem a regra
    assert json.loads(dashboard.OUTPUT.read_text())["criteria"]["furnished_only"] == ["aluguel"]


def test_digest_drops_items_queued_before_the_rule():
    from imoveis import __main__ as app
    from imoveis.common import Config
    item = lambda k, **kw: dict(kind="novo", key=k, business="aluguel", nb="Itaim Bibi", area=150, price=1e4, old=None, url=f"https://z/{k}#",
                                addr="", bedrooms=3, source="zap", pct=None, scope=None, median=None, listed=True, **kw)
    items = [item("a", tags=["piscina no prédio"]), item("b", tags=["fotos com mobília"]), item("c", tags=[], furnished=True)]
    out = "\n".join(t for t, _ in app.digest_messages("2026-12-30", items, Config(["Itaim Bibi"], furnished_only=("aluguel",)))[1])
    assert "z/a#" not in out and "z/b#" in out and "z/c#" in out


def test_config_only_furnished():
    from imoveis.common import Config
    assert Config.load().furnished_only == ("aluguel",)
