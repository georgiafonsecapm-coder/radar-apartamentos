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
                        "medias": [{"type": "VIDEO", "url": "v"}] + [{"type": "IMAGE", "url": f"https://x/{{action}}/{{width}}x{{height}}/{i}/{{description}}.jpg"} for i in range(30)],
                        "pricingInfos": [{"businessType": "RENTAL", "price": "10000"}], "address": {"neighborhood": "Vila Olímpia"}}}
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
