"""Regressionstests für Bugs aus dem Review (Web, Konten, Claude-Anmeldung)."""
import json

import pytest
from fastapi.testclient import TestClient

from akari import config as C


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    root = (tmp_path / "Berufsschule").resolve()
    root.mkdir()
    monkeypatch.setattr(C, "ROOT", root)
    monkeypatch.setattr(C, "TRUSTED_PROXIES", {"testclient"})
    from akari import users
    users.create("lukas", "akari-test-1", admin=True, root=root)
    users.create("max", "max-pw-123")
    from akari.web import create_app
    with TestClient(create_app(watch=False)) as c:
        yield c, root


def _try(c, name, pw, ip="1.1.1.1"):
    r = c.post("/login", data={"name": name, "passwort": pw}, headers={"cf-connecting-ip": ip}, follow_redirects=False)
    return r.headers["location"]


def test_bremse_zaehlt_namen_ohne_leerzeichen(app_client):
    c, _ = app_client
    variants = ["max", " max", "max ", "  max", "MAX"]
    for i in range(20):  # von vielen IPs, je ein Fehlversuch
        assert _try(c, variants[i % len(variants)], "falsch!!", ip=f"10.0.0.{i}") == "/login?falsch=1"
    assert _try(c, "max", "max-pw-123", ip="10.0.1.1") == "/login?gesperrt=1"


def test_eigener_login_setzt_bremse_nicht_zurueck(app_client):
    c, _ = app_client
    for _ in range(4):
        assert _try(c, "max", "falsch!!") == "/login?falsch=1"
    assert _try(c, "lukas", "akari-test-1") == "/"
    c.cookies.clear()
    assert _try(c, "max", "falsch!!") == "/login?falsch=1"
    assert _try(c, "max", "max-pw-123") == "/login?gesperrt=1"


def test_ip_header_nur_von_vertrauenswuerdigem_proxy(app_client, monkeypatch):
    c, _ = app_client
    monkeypatch.setattr(C, "TRUSTED_PROXIES", set())
    for i in range(5):  # gefälschte Header zählen nicht als neue IP
        _try(c, "max", "falsch!!", ip=f"10.9.9.{i}")
    assert _try(c, "max", "max-pw-123", ip="10.9.9.99") == "/login?gesperrt=1"


def test_neues_konto_erbt_keine_alte_ablage(app_client):
    from akari import users
    old = users.get("max").root
    (old / "Mathe").mkdir()
    (old / "Mathe" / "geheim.txt").write_text("x")
    users.delete("max")
    neu = users.create("max", "max-pw-999")
    assert neu.root != old
    assert not any(neu.root.iterdir())


def test_html_dateien_nur_als_download(app_client):
    c, root = app_client
    (root / "Info").mkdir()
    (root / "Info" / "x.html").write_text("<script>alert(1)</script>")
    (root / "Info" / "bild.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
    (root / "Info" / "blatt.pdf").write_bytes(b"%PDF-1.4\n%%EOF")
    assert _try(c, "lukas", "akari-test-1") == "/"
    for name in ("x.html", "bild.svg"):
        r = c.get(f"/files/Info/{name}")
        assert r.headers["content-disposition"].startswith("attachment"), name
        assert r.headers["x-content-type-options"] == "nosniff"
    r = c.get("/files/Info/blatt.pdf")
    assert r.headers["content-disposition"].startswith("inline")


def test_kaputter_glas_wert_bricht_theme_nicht(app_client, tmp_path):
    c, _ = app_client
    C.PALETTE.write_text(json.dumps({"ember": "ff8800", "app_glass": "viel"}))
    r = c.get("/theme.css")
    assert r.status_code == 200 and "--ember: #ff8800" in r.text


def test_fehlertext_kommt_nicht_aus_der_url():
    html = (C.__file__.rsplit("/", 1)[0] + "/static/login.html")
    src = open(html, encoding="utf-8").read()
    assert 'q.get("fehler")' not in src or "FEHLER[" in src


def test_token_nur_vollstaendig():
    from akari.claude_login import _TOKEN, _URL
    tok = "sk-ant-oat01-" + "a" * 60
    assert _TOKEN.search(tok[:40]) is None                  # noch nicht fertig übertragen
    assert _TOKEN.search(tok + "\n").group(0) == tok
    url = "https://claude.ai/oauth/authorize?code=true&client_id=abc"
    assert _URL.search(url[:30]) is None and _URL.search(url[:45]) is None
    assert _URL.search(url + "\r\n").group(0) == url


def test_einstellungen_atomar(tmp_path, monkeypatch):
    from akari import settings
    calls = []
    import akari.jsonio as J
    real = J.write_json
    monkeypatch.setattr(J, "write_json", lambda p, d, **k: (calls.append(p), real(p, d, **k)))
    settings.set_backend("api")
    assert calls and settings.get_backend() == "api"
