"""End-to-end-Tests ohne echte API: Fake-Clients ersetzen die Claude API und Claude Code (siehe conftest.py)."""
import json
import os
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from akari import config as C
from akari import library as L


def make_sheet(path: Path, text="Aufgabe 1: Was bedeutet OSI?"):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((60, 80), text, fontsize=11)
    pg.draw_line((60, 110), (500, 110))
    pg.draw_line((60, 130), (500, 130))
    pg.insert_text((60, 170), "☐ richtig   ☐ falsch", fontsize=11, fontname="china-s")
    pg.draw_rect(pymupdf.Rect(60, 200, 300, 260))
    doc.save(path)


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = (tmp_path / "Berufsschule").resolve()
    make_sheet(r / "ITS" / "01_OSI" / "01_Altes_Blatt.pdf")
    (r / "Riedenburg").mkdir()
    (r / "Riedenburg" / "praesi.odp").write_bytes(b"x")
    monkeypatch.setattr(C, "ROOT", r)
    monkeypatch.setattr(C, "BACKEND", "")
    L.set_ausgenommen(["Riedenburg"])
    return r


class FakeStream:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return SimpleNamespace(
            stop_reason="end_turn", stop_details=None,
            content=[SimpleNamespace(type="text", text=json.dumps(self.payload))],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=500, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class FakeClient:
    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(kw)
        p = self.payloads.pop(0)
        if isinstance(p, BaseException):  # z. B. Verbindungsabbruch simulieren
            raise p
        return FakeStream(p)


ITEMS = [
    {"page": 1, "kind": "lines", "x0": 60, "y0": 110, "x1": 500, "y1": 130, "text": "Open Systems Interconnection – Referenzmodell mit 7 Schichten.",
     "font_size": 10, "align": "left", "line_spacing": 20},
    {"page": 1, "kind": "cross", "x0": 60, "y0": 160, "x1": 70, "y1": 170, "text": "", "font_size": 9, "align": "left", "line_spacing": 0},
    {"page": 1, "kind": "text", "x0": 62, "y0": 202, "x1": 298, "y1": 258, "text": "Schicht 1 bis 7", "font_size": 9, "align": "left", "line_spacing": 0},
]
PLAN = {"is_worksheet": True, "reason": "Aufgaben", "items": ITEMS,
        "appendix": [{"title": "Lösung zu Aufgabe 2", "text": "Ausführliche Lösung …"}], "notes": "Alles beantwortet."}
REVIEW_OK = {"all_ok": True, "problems": [], "items": [], "appendix": [], "notes": ""}
NO_SHEET = {"is_worksheet": False, "reason": "nur Infotext", "items": [], "appendix": [], "notes": ""}


def vs(thema="01_OSI", neu=False, art="arbeitsblatt", titel="OSI Fragen ausgefüllt", fach="ITS"):
    return {"fach": fach, "thema": thema, "thema_ist_neu": neu, "art": art, "titel": titel, "begruendung": "passt"}


def filler(*payloads):
    from akari.claude_fill import Filler
    return Filler(log=print, client=FakeClient(*payloads))


# ------------------------------------------------------------------ Grundlagen

def test_naming():
    from akari.naming import clean, display, numbered
    assert clean("IPv4 Subnetting – Zusatzaufgaben: Teil 2?") == "IPv4_Subnetting_Zusatzaufgaben_Teil_2"
    assert numbered(3, "TCP Handshake", ".pdf") == "03_TCP_Handshake.pdf"
    assert display("04_IPv4_Subnetting") == "IPv4 Subnetting"


def test_layout_and_png(root):
    from akari.pdflayout import page_layout, page_png
    doc = pymupdf.open(root / "ITS/01_OSI/01_Altes_Blatt.pdf")
    lay = page_layout(doc[0])
    assert "Aufgabe 1" in lay and "H y=110: 60-500" in lay and "R 60,200,300,260" in lay
    assert page_png(doc, 0, 80)[:4] == b"\x89PNG"


def test_location_and_pairing(root):
    f = root / "ITS/01_OSI/02_X_ausgefuellt.pdf"
    loc = L.location(f)
    assert loc.topic == "01_OSI" and loc.sorted and loc.fach == root / "ITS"
    o = root / "ITS/Originale/01_OSI/02_X.pdf"; make_sheet(o); make_sheet(f)
    assert L.originals_for(f) == [o] and L.filled_target(o) == f
    assert L.location(root / "Riedenburg/praesi.odp").fach is None


def test_baseline_and_pending(root):
    st = L.State()
    assert L.baseline(st) == 1 and L.pending(st) == []
    new = root / "ITS/Neu.pdf"; make_sheet(new)
    (root / "Eingang" / "foto.jpg").write_bytes(b"x")
    bundle = root / "ITS/Tool"; bundle.mkdir(); (bundle / "a.py").write_text("x"); (bundle / "b.exe").write_bytes(b"x")
    (root / "Riedenburg/neu.pdf").write_bytes(b"x")
    got = L.pending(st)
    assert set(got) == {new, root / "Eingang/foto.jpg", bundle}
    assert [f["name"] for f in L.tree(st)] == ["ITS"]


# ------------------------------------------------------------------ Einsortieren + Ausfüllen

def test_einsortieren_und_ausfuellen(root):
    from akari.claude_fill import Filler
    from akari.pipeline import process
    L.baseline(L.State())
    new = root / "ITS/Neu Blatt V1.0.pdf"; make_sheet(new)
    asker, fl = FakeClient(vs()), FakeClient(PLAN, REVIEW_OK)
    assert process(new, log=print, filler=Filler(log=print, client=fl), ask_client=asker) == "ausgefuellt"
    filled = root / "ITS/01_OSI/02_OSI_Fragen_ausgefuellt.pdf"
    assert filled.exists() and not new.exists()
    assert (root / "ITS/Originale/01_OSI/02_OSI_Fragen.pdf").exists()
    d = pymupdf.open(filled)
    assert len(d) == 2 and "Open Systems Interconnection" in d[0].get_text()
    assert fl.requests[0]["model"] == C.MODEL and fl.requests[0]["fallbacks"] == "default"
    assert "01_OSI" in asker.requests[0]["messages"][0]["content"]       # Claude kennt die vorhandenen Themen
    t = L.tree(L.State())[0]["themen"][0]
    doc = next(x for x in t["dateien"] if x["filled"])
    assert doc["name"] == "OSI Fragen" and doc["art"] == "arbeitsblatt" and doc["original"].endswith("Originale/01_OSI/02_OSI_Fragen.pdf")


def test_neues_thema_und_skript(root):
    from akari.pipeline import process
    L.baseline(L.State())
    new = root / "ITS/info.pdf"; make_sheet(new, "Infotext IPv4")
    assert process(new, log=print, ask_client=FakeClient(vs("IPv4 Subnetting", True, "skript", "IPv4 Grundlagen"))) == "einsortiert"
    p = root / "ITS/02_IPv4_Subnetting/01_IPv4_Grundlagen.pdf"
    assert p.exists() and L.State().get(L.rel(p))["art"] == "skript"
    assert L.pending(L.State()) == []
    t = L.tree(L.State())[0]["themen"][1]
    assert t["titel"] == "IPv4 Subnetting" and t["dateien"][0]["art"] == "skript"


def test_kein_arbeitsblatt_wird_skript(root):
    from akari.pipeline import process
    L.baseline(L.State())
    new = root / "ITS/x.pdf"; make_sheet(new)
    assert process(new, log=print, filler=filler(NO_SHEET), ask_client=FakeClient(vs(titel="Info"))) == "kein_arbeitsblatt"
    p = root / "ITS/01_OSI/02_Info.pdf"
    assert p.exists() and L.State().get(L.rel(p))["art"] == "skript"


def test_eingang_waehlt_fach(root):
    from akari.pipeline import process
    L.baseline(L.State())
    new = root / "Eingang" / "trade.pdf"; make_sheet(new, "Trade fairs")
    asker = FakeClient(vs("Trade Fairs", True, "skript", "Trade Fairs Vocabulary", fach="Englisch"))
    process(new, log=print, ask_client=asker)
    assert (root / "Englisch/01_Trade_Fairs/01_Trade_Fairs_Vocabulary.pdf").exists()
    assert (root / "Englisch/Originale").is_dir()
    assert "Riedenburg" not in asker.requests[0]["messages"][0]["content"]


def test_review_correction_and_refill(root):
    from akari.pipeline import process
    L.baseline(L.State())
    new = root / "ITS/Neu.pdf"; make_sheet(new)
    fixed = dict(REVIEW_OK, all_ok=False, problems=["zu klein"], items=ITEMS[:1], appendix=[], notes="korrigiert")
    process(new, log=print, filler=filler(PLAN, fixed, REVIEW_OK), ask_client=FakeClient(vs()))
    filled = root / "ITS/01_OSI/02_OSI_Fragen_ausgefuellt.pdf"
    assert len(pymupdf.open(filled)) == 1
    orig = root / "ITS/Originale/01_OSI/02_OSI_Fragen.pdf"
    process(orig, log=print, force=True, filler=filler(PLAN, REVIEW_OK))
    assert len(pymupdf.open(filled)) == 2 and orig.exists()
    assert list((root / ".akari/backup").rglob("02_OSI_Fragen_ausgefuellt.pdf"))


def test_zip(root):
    from akari.pipeline import process
    L.baseline(L.State())
    src = root / "s.pdf"; make_sheet(src, "Infotext")
    zp = root / "ITS/paket.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.write(src, "Ordner/Info.pdf")
        z.writestr("../../boese.pdf", b"x")
        z.writestr("__MACOSX/._x", b"x")
    src.unlink()
    assert process(zp, log=print, ask_client=FakeClient(vs(art="skript", titel="Info"))) == "entpackt"
    assert (root / "ITS/01_OSI/02_Info.pdf").exists()
    assert (root / "ITS/Originale/ZIP-Archive/paket.zip").exists()
    assert not list(root.parent.glob("boese*")) and not list(root.rglob("boese.pdf"))


def test_safe_path(root):
    with pytest.raises(ValueError):
        L.safe_path("../../etc/passwd")


def test_umordnen_mit_original(root):
    from akari.organize import ablegen
    f = root / "ITS/01_OSI/02_X_ausgefuellt.pdf"; make_sheet(f)
    o = root / "ITS/Originale/01_OSI/02_X.pdf"; make_sheet(o)
    L.State().set(L.rel(f), "ausgefuellt", "ok", art="arbeitsblatt")
    new = ablegen(f, {"fach": "ITS", "thema": "VLAN", "art": "arbeitsblatt", "titel": "VLAN Aufgaben", "lehrjahr": 2})
    assert new == root / "ITS/02_VLAN/01_VLAN_Aufgaben_ausgefuellt.pdf"
    assert (root / "ITS/Originale/02_VLAN/01_VLAN_Aufgaben.pdf").exists() and not o.exists()
    assert L.State().get(L.rel(new))["status"] == "ausgefuellt"
    assert L.State().thema("ITS/02_VLAN")["lehrjahr"] == 2
    # nur Titel ändern → Nummer bleibt
    new2 = ablegen(new, {"fach": "ITS", "thema": "02_VLAN", "art": "arbeitsblatt", "titel": "VLAN Übung"})
    assert new2.name == "01_VLAN_Übung_ausgefuellt.pdf" and L.originals_for(new2)[0].name == "01_VLAN_Übung.pdf"


# ------------------------------------------------------------------ Umstellung alte Ablage → Akari

def test_umstellung_alte_ablage(tmp_path, monkeypatch):
    from akari import migrate, organize as O
    r = (tmp_path / "Alt").resolve()
    monkeypatch.setattr(C, "ROOT", r)
    make_sheet(r / "1. Lehrjahr/ITS/01_Transport/Arbeitsblätter/01_TCP_ausgefuellt.pdf")
    make_sheet(r / "1. Lehrjahr/ITS/Originale/01_Transport/01_TCP.pdf")
    make_sheet(r / "2. Lehrjahr/ITS/01_OSI/Arbeitsblätter/01_Paketreise_ausgefuellt.pdf")
    make_sheet(r / "2. Lehrjahr/ITS/Originale/01_OSI/01_Paketreise.pdf")
    make_sheet(r / "2. Lehrjahr/ITS/Originale/01_OSI/02_Belegsatz.pdf")
    make_sheet(r / "2. Lehrjahr/ITS/01_OSI/Skripte/01_Infoblatt.pdf", "Info")
    (r / "2. Lehrjahr/ITS/01_OSI/Material/01_Tool").mkdir(parents=True)
    (r / "2. Lehrjahr/ITS/01_OSI/Material/01_Tool/x.exe").write_bytes(b"x")
    (r / "2. Lehrjahr/ITS/Originale/ZIP-Archive").mkdir(parents=True)
    (r / "2. Lehrjahr/ITS/Originale/ZIP-Archive/a.zip").write_bytes(b"zip")
    (r / "Riedenburg").mkdir(); (r / "Riedenburg/p.odp").write_bytes(b"x")
    old_state = r / ".schulablage/state.json"; old_state.parent.mkdir()
    old_state.write_text(json.dumps({"files": {"2. Lehrjahr/ITS/01_OSI/Skripte/01_Infoblatt.pdf": {"status": "bestand"}}}))
    assert migrate.needed()
    migrate.run(apply=True)
    assert not migrate.needed() and not (r / "1. Lehrjahr").exists() and not (r / "2. Lehrjahr").exists()
    its = r / "ITS"
    assert (its / "01_Transport/01_TCP_ausgefuellt.pdf").exists() and (its / "Originale/01_Transport/01_TCP.pdf").exists()
    assert (its / "02_OSI/01_Paketreise_ausgefuellt.pdf").exists() and (its / "Originale/02_OSI/01_Paketreise.pdf").exists()
    assert (its / "Originale/02_OSI/02_Belegsatz.pdf").exists()
    assert (its / "02_OSI/03_Infoblatt.pdf").exists() and (its / "02_OSI/04_Tool/x.exe").exists()
    assert (its / "Originale/ZIP-Archive/a.zip").exists() and (r / "Riedenburg/p.odp").exists()
    st = L.State()
    assert st.get("ITS/02_OSI/03_Infoblatt.pdf") == {"status": "bestand", "art": "skript"}
    assert st.thema("ITS/01_Transport")["lehrjahr"] == 1 and st.thema("ITS/02_OSI")["lehrjahr"] == 2
    assert L.ausgenommen() == {"Riedenburg"} and [f["name"] for f in L.tree(st)] == ["ITS"]
    # rückgängig
    for j in sorted((r / ".akari/journal").glob("*.json")):
        O.undo(j)
    assert (r / "2. Lehrjahr/ITS/01_OSI/Material/01_Tool/x.exe").exists()
    assert (r / "1. Lehrjahr/ITS/Originale/01_Transport/01_TCP.pdf").exists()


def test_ordnen_und_undo(root):
    from akari import organize as O
    fach = root / "AP"
    make_sheet(fach / "java" / "ueb_java_listen_ausgefuellt.pdf")
    make_sheet(fach / "Originale" / "java" / "ueb_java_listen.pdf")
    make_sheet(fach / "java" / "w_java-grundlagen.pdf", "Info Java")
    (fach / "lose.txt").write_text("Notiz")
    L.baseline(L.State())
    items = O.collect(fach)
    ids = {it["main"].name: it["id"] for it in items}
    answer = {"themen": [{"name": "Java Grundlagen", "dateien": [
        {"id": ids["w_java-grundlagen.pdf"], "art": "skript", "titel": "Java Grundlagen"},
        {"id": ids["ueb_java_listen_ausgefuellt.pdf"], "art": "arbeitsblatt", "titel": "Listen ausgefüllt"}]}]}
    j = O.apply(O.plan(fach, client=FakeClient(answer)))
    assert (fach / "01_Java_Grundlagen/01_Java_Grundlagen.pdf").exists()
    assert (fach / "01_Java_Grundlagen/02_Listen_ausgefuellt.pdf").exists() and (fach / "Originale/01_Java_Grundlagen/02_Listen.pdf").exists()
    assert (fach / "02_Sonstiges/01_lose.txt").exists() and not (fach / "java").exists()
    assert L.State().get("AP/01_Java_Grundlagen/01_Java_Grundlagen.pdf")["art"] == "skript"
    O.undo(j)
    assert (fach / "java/ueb_java_listen_ausgefuellt.pdf").exists() and (fach / "lose.txt").exists()


# ------------------------------------------------------------------ Konten

def test_users_and_sessions(tmp_path):
    from akari import users
    u = users.create("Max.Muster", "geheim123", root=tmp_path / "m")
    assert u.name == "max.muster" and u.root == (tmp_path / "m").resolve() and not u.admin
    with pytest.raises(ValueError):
        users.create("max.muster", "geheim123")
    with pytest.raises(ValueError):
        users.create("x y", "geheim123")
    with pytest.raises(ValueError):
        users.create("kurz", "123")
    assert users.verify("max.muster", "falsch!!") is None and users.verify("MAX.MUSTER", "geheim123").name == "max.muster"
    tok = users.make_session(u)
    assert users.check_session(tok).name == "max.muster"
    assert users.check_session(tok[:-2] + "xx") is None
    users.set_password("max.muster", "neuesPasswort")
    assert users.check_session(tok) is None                       # alte Sitzungen ungültig
    from sqlalchemy import select
    from akari import db
    with db.engine().connect() as con:
        stored = con.execute(select(db.users.c.pw, db.users.c.salt)).all()
    assert stored and all("geheim123" not in pw and "neuesPasswort" not in pw for pw, _ in stored)


# ------------------------------------------------------------------ Web

def _wait(c):
    for _ in range(150):
        jobs = c.get("/api/jobs").json()
        if jobs and jobs[0]["status"] not in ("wartet", "läuft"):
            return jobs
        time.sleep(0.1)
    return c.get("/api/jobs").json()


def _wait_inbox(c):
    for _ in range(100):
        items = c.get("/api/neu").json()
        if items and all(i["status"] != "analysiert" for i in items):
            return items
        time.sleep(0.05)
    return c.get("/api/neu").json()


def _login(c, name, pw):
    r = c.post("/login", data={"name": name, "passwort": pw}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/", r.text


def test_web(root, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from akari import inbox, pipeline
    from akari.claude_fill import Filler
    monkeypatch.setattr(pipeline, "Filler", lambda log: Filler(log=log, client=FakeClient(PLAN, REVIEW_OK)))
    real = inbox.vorschlagen
    monkeypatch.setattr(inbox, "vorschlagen", lambda p, log, **kw: real(p, log, **{**kw, "client": FakeClient(vs(titel="Upload"))}))
    (tmp_path / "palette.json").write_text(json.dumps({"ember": "ff8800", "base": "000000"}))
    from akari.web import create_app
    with TestClient(create_app(watch=False)) as c:
        # Ersteinrichtung: erstes Konto bekommt die vorhandene Ablage
        assert c.get("/", follow_redirects=False).headers["location"] == "/setup"
        assert "setup" in c.get("/setup").text
        r = c.post("/setup", data={"name": "lukas", "passwort": "akari-test-1"}, follow_redirects=False)
        assert r.status_code == 303
        assert c.get("/api/me").json() == {"name": "lukas", "anzeigename": "lukas", "admin": True, "watch": False}
        t = c.get("/api/tree").json()
        assert [f["name"] for f in t["faecher"]] == ["ITS"]
        assert t["faecher"][0]["themen"][0]["dateien"][0]["status"] == "bestand"
        # Hotaru-Design
        css = c.get("/theme.css").text
        assert "--ember: #ff8800" in css and "--base: #000000" in css and "--sage: #90b07a" in css
        assert "<svg" in c.get("/logo.svg").text and "{{" not in c.get("/logo.svg").text
        # Drop-Fenster: hochladen → Vorschlag → ändern → ablegen & ausfüllen
        src = root / "x.pdf"; make_sheet(src)
        r = c.post("/api/neu", files={"files": ("Upload Blatt.pdf", src.read_bytes(), "application/pdf")})
        assert r.status_code == 200, r.text
        it = _wait_inbox(c)[0]
        assert it["status"] == "bereit" and it["vorschlag"]["thema"] == "01_OSI" and it["vorschlag"]["art"] == "arbeitsblatt"
        assert it["ziel"]["pfad"] == "ITS/01_OSI/02_Upload.pdf"
        assert c.get(f"/api/neu/{it['id']}/seite").content[:4] == b"\x89PNG"
        w = {"fach": "ITS", "thema": "Subnetting", "art": "arbeitsblatt", "titel": "Subnetting Übung", "lehrjahr": 2}
        z = c.post(f"/api/neu/{it['id']}/vorschau", json=w).json()
        assert z == {"pfad": "ITS/02_Subnetting/01_Subnetting_Übung.pdf", "neu_fach": False, "neu_thema": True}
        r = c.post(f"/api/neu/{it['id']}/ablegen", json={**w, "ausfuellen": True}).json()
        assert r["rel"] == "ITS/02_Subnetting/01_Subnetting_Übung.pdf" and r["job"]
        jobs = _wait(c)
        assert jobs[0]["status"] == "ausgefuellt", jobs
        filled = "ITS/02_Subnetting/01_Subnetting_Übung_ausgefuellt.pdf"
        assert jobs[0]["rel"] == filled and c.get("/api/neu").json() == []
        tt = c.get("/api/tree").json()["faecher"][0]["themen"][1]
        assert tt["lehrjahr"] == 2 and tt["dateien"][0]["filled"] == filled
        # Viewer
        v = c.get("/api/view", params={"rel": filled}).json()
        assert v["kind"] == "pdf" and len(v["pages"]) == 2 and v["original"] == "ITS/Originale/02_Subnetting/01_Subnetting_Übung.pdf"
        assert c.get("/render", params={"rel": v["original"], "p": 0, "w": 500}).content[:4] == b"\x89PNG"
        assert c.get("/render", params={"rel": v["original"], "p": 9}).status_code == 404
        # Verschieben (Bearbeiten) mit Original
        r = c.post("/api/umordnen", json={"rel": filled, "fach": "ITS", "thema": "01_OSI", "art": "arbeitsblatt", "titel": "Subnetting"}).json()
        assert r["rel"] == "ITS/01_OSI/02_Subnetting_ausgefuellt.pdf"
        assert (root / "ITS/Originale/01_OSI/02_Subnetting.pdf").exists()
        # Sicherheit
        assert c.get("/files/../../etc/passwd").status_code == 404
        assert c.get("/files/.akari/state.json").status_code == 404
        assert c.get("/api/view", params={"rel": ".akari/state.json"}).status_code == 404
        assert c.get("/files/Riedenburg/../ITS/01_OSI/01_Altes_Blatt.pdf").status_code == 200
        # Als Skript markieren
        assert c.post("/api/ignore", json={"rel": "ITS/01_OSI/01_Altes_Blatt.pdf"}).json()["rel"] == "ITS/01_OSI/01_Altes_Blatt.pdf"
        assert L.State().get("ITS/01_OSI/01_Altes_Blatt.pdf")["art"] == "skript"
        # zweites Konto: eigene, leere Ablage – sieht nichts von lukas
        assert c.post("/api/users", json={"name": "max", "passwort": "max-pw-123", "anzeigename": "Max"}).status_code == 200
        assert c.post("/api/users", json={"name": "max", "passwort": "max-pw-123"}).status_code == 400
        c.post("/logout")
        assert c.get("/api/tree").status_code == 401
        _login(c, "max", "max-pw-123")
        assert c.get("/api/tree").json()["faecher"] == [] and c.get("/api/jobs").json() == []
        assert c.get("/files/ITS/01_OSI/01_Altes_Blatt.pdf").status_code == 404
        assert c.get("/api/users").status_code == 403 and c.post("/api/settings", json={"backend": "api"}).status_code == 403
        assert c.post("/api/passwort", json={"alt": "falsch", "neu": "xxxxxxxx"}).status_code == 400
        assert c.post("/api/passwort", json={"alt": "max-pw-123", "neu": "max-pw-456"}).status_code == 200
        assert c.get("/api/me").json()["name"] == "max"           # Sitzung läuft mit neuem Passwort weiter
        r = c.post("/api/neu", data={"fach": "Mathe"}, files={"files": ("m.txt", b"Integrale", "text/plain")})
        assert r.status_code == 200
        it = _wait_inbox(c)[0]
        c.post(f"/api/neu/{it['id']}/ablegen", json={"fach": "Mathe", "thema": "Analysis", "art": "skript", "titel": "Integrale"})
        mroot = C.DATA / "ablagen" / "max"
        assert (mroot / "Mathe/01_Analysis/01_Integrale.txt").exists() and not (root / "Mathe").exists()
        c.post("/logout")
        r = c.post("/login", data={"name": "lukas", "passwort": "falsch!!"}, follow_redirects=False)
        assert "falsch" in r.headers["location"]
        _login(c, "lukas", "akari-test-1")
        assert [f["name"] for f in c.get("/api/tree").json()["faecher"]] == ["ITS"]
        assert c.delete("/api/users/max").status_code == 200 and mroot.exists()


def test_watcher(root):
    from akari.pipeline import Worker
    from akari import watch as W
    L.baseline(L.State())
    submitted = []
    w = Worker(); w.submit = lambda p, force=False: submitted.append(p)
    wt = W.Watcher(w, log=print, root=root)
    new = root / "Eingang" / "Neu.pdf"; make_sheet(new)
    wt.scan(); assert submitted == []
    old = time.time() - 10; os.utime(new, (old, old))
    wt.scan(); wt.scan()
    assert submitted == [new]


# ------------------------------------------------------------------ Abo-Backend (Claude Code)

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys, pathlib
a = sys.argv[1:]
log = pathlib.Path(os.environ["FAKE_LOG"])
with log.open("a") as f:
    f.write(json.dumps({"args": a, "cwd": os.getcwd(), "key": "ANTHROPIC_API_KEY" in os.environ}) + "\n")
if os.environ.get("FAKE_FAIL"):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Claude AI usage limit reached"}))
    sys.exit(1)
schema = json.loads(a[a.index("--json-schema") + 1])
props = schema["properties"]
cwd = pathlib.Path(os.getcwd())
if "ueberblick" in props:
    assert a[a.index("--tools") + 1] == "Read" and list(cwd.glob("material_*.txt"))
    out = json.loads(os.environ["FAKE_ZF"])
elif "thema" in props:
    assert a[a.index("--tools") + 1] == ""
    out = json.loads(os.environ["FAKE_EIN"])
elif "all_ok" in props:
    assert "--resume" in a and list(cwd.glob("pruefung1_*.png"))
    out = {"all_ok": True, "problems": [], "items": [], "appendix": [], "notes": ""}
else:
    assert (cwd / "layout_01.txt").exists() and (cwd / "seite_01.png").exists()
    out = json.loads(os.environ["FAKE_PLAN"])
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "s-1",
                  "structured_output": out, "usage": {"input_tokens": 5, "output_tokens": 7}}))
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"; bindir.mkdir()
    exe = bindir / "claude"; exe.write_text(FAKE_CLAUDE); exe.chmod(0o755)
    monkeypatch.setattr(C, "CLAUDE_BIN", str(exe))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FAKE_PLAN", json.dumps(PLAN))
    monkeypatch.setenv("FAKE_EIN", json.dumps(vs(titel="Abo Blatt")))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-nicht-weitergeben")
    return tmp_path / "calls.jsonl"


def test_abo_backend(root, fake_claude):
    from akari.pipeline import process
    from akari import settings
    settings.set_backend("abo")
    L.baseline(L.State())
    new = root / "ITS/Neu.pdf"; make_sheet(new)
    assert process(new, log=print) == "ausgefuellt"
    filled = root / "ITS/01_OSI/02_Abo_Blatt_ausgefuellt.pdf"
    assert filled.exists()
    calls = [json.loads(x) for x in fake_claude.read_text().splitlines()]
    assert len(calls) == 3 and not any(c["key"] for c in calls)      # API-Key nie an Claude Code weitergereicht
    assert calls[2]["args"][calls[2]["args"].index("--resume") + 1] == "s-1"
    assert not Path(calls[1]["cwd"]).exists()
    assert L.State().get(L.rel(filled))["kosten"] == "Abo"


def test_auto_falls_back_to_api(root, fake_claude, monkeypatch):
    from akari import claude_fill
    from akari.claude_fill import Filler
    monkeypatch.setenv("FAKE_FAIL", "1")
    fake = FakeClient(PLAN, REVIEW_OK)
    monkeypatch.setattr(claude_fill.anthropic, "Anthropic", lambda: fake)
    logs = []
    f = Filler(log=logs.append, backend="auto")
    assert f.order == ["abo", "api"]
    res = f.fill(str(root / "ITS/01_OSI/01_Altes_Blatt.pdf"), str(root / "out.pdf"), "x")
    assert res.backend == "api" and any("usage limit" in m and "versuche Claude API" in m for m in logs)


def test_settings(root, monkeypatch):
    from akari import settings
    assert settings.get_backend() == "auto"
    settings.set_backend("api")
    assert settings.backend_order() == ["api"]
    from akari import db
    assert db.get_setting("backend") == "api"
    with pytest.raises(ValueError):
        settings.set_backend("quatsch")
    monkeypatch.setattr(C, "BACKEND", "abo")
    assert settings.get_backend() == "abo"


def test_db_import_alter_json(tmp_path, monkeypatch):
    """Vorhandene JSON-Daten (vor der Datenbank) werden beim ersten Start übernommen und umbenannt."""
    from akari import db, users
    r = tmp_path / "alt"; (r / ".akari").mkdir(parents=True)
    C.DATA.mkdir(parents=True, exist_ok=True)
    (C.DATA / "users.json").write_text(json.dumps({"users": {"anna": {
        "pw": "aa", "salt": "bb", "root": str(r), "admin": True, "anzeigename": "Anna", "erstellt": "2026-01-01 10:00"}}}))
    (C.DATA / "settings.json").write_text(json.dumps({"backend": "abo"}))
    (r / ".akari/state.json").write_text(json.dumps({
        "files": {"ITS/01_OSI/01_A.pdf": {"status": "fertig", "note": "n", "art": "arbeitsblatt", "kosten": "0,10 €", "x": 1}},
        "themen": {"ITS/01_OSI": {"lehrjahr": 2}}}))
    (r / ".akari/ablage.json").write_text(json.dumps({"ausgenommen": ["Riedenburg"]}))
    db.dispose_all()
    db.metadata.drop_all(db.create_engine(db.url()))
    assert users.get("anna").admin and db.get_setting("backend") == "abo"
    with L.use_root(r):
        L.State.reset()
        st = L.State()
        assert st.initialized
        assert st.get("ITS/01_OSI/01_A.pdf") == {"status": "fertig", "note": "n", "art": "arbeitsblatt", "kosten": "0,10 €", "x": 1}
        assert st.thema("ITS/01_OSI") == {"lehrjahr": 2} and L.ausgenommen() == {"Riedenburg"}
        st.rename("ITS/01_OSI", "ITS/02_OSI")
        assert st.get("ITS/02_OSI/01_A.pdf")["status"] == "fertig" and st.thema("ITS/02_OSI") == {"lehrjahr": 2}
    assert not (C.DATA / "users.json").exists() and (C.DATA / "users.json.importiert").exists()
    assert (r / ".akari/state.json.importiert").exists()


# ------------------------------------------------------------------ Verbindungsabbrüche

def _offline():
    import anthropic, httpx
    return anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


def test_pruefrunde_abgebrochen_ergebnis_bleibt(root):
    """Netz weg in der Prüfrunde: die fertigen Antworten werden trotzdem gespeichert, mit Hinweis."""
    from akari.claude_fill import Filler
    from akari.pipeline import fill_file
    p = root / "ITS/01_OSI/01_Altes_Blatt.pdf"
    assert fill_file(p, log=print, filler=Filler(log=print, client=FakeClient(PLAN, _offline()))) == "ausgefuellt"
    filled = next(root.rglob("*_ausgefuellt.pdf"))
    assert "Open Systems Interconnection" in pymupdf.open(filled)[0].get_text()
    st = L.State().get(L.rel(filled))
    assert st["status"] == "ausgefuellt" and st["note"].startswith("⚠ Nicht geprüft") and "Alles beantwortet" in st["note"]


def test_verbindungsfehler_automatischer_neuversuch(root, monkeypatch):
    """Netz weg beim Planen: Status Fehler mit Uhrzeit, später automatisch erneut – dann erfolgreich."""
    from akari import claude_fill, settings
    from akari.pipeline import Worker
    settings.set_backend("api")
    fake = FakeClient(_offline(), PLAN, REVIEW_OK)
    monkeypatch.setattr(claude_fill.anthropic, "Anthropic", lambda *a, **k: fake)
    monkeypatch.setattr(C, "RETRY_MINUTES", [0.02])          # 1,2 s statt Minuten
    L.baseline(L.State())
    p = root / "ITS/01_OSI/01_Altes_Blatt.pdf"; r = L.rel(p)
    w = Worker(); w.start()
    job = w.submit(p, force=True)
    seen_retry_note = False
    for _ in range(200):
        st = L.State().get(r) or {}
        seen_retry_note |= st.get("status") == "fehler" and "neuer Versuch um" in st.get("note", "")
        done = [f for f in root.rglob("*_ausgefuellt.pdf") if (L.State().get(L.rel(f)) or {}).get("status") == "ausgefuellt"]
        if done:
            break
        time.sleep(0.1)
    assert seen_retry_note and job.status == "fehler"
    filled = next(root.rglob("*_ausgefuellt.pdf"))
    assert L.State().get(L.rel(filled))["status"] == "ausgefuellt" and len(fake.requests) == 3


def test_fehlerarten():
    from akari.claude_fill import _net_problem
    assert _net_problem("API Error: Connection error.") and _net_problem("request timed out")
    assert not _net_problem("Claude AI usage limit reached") and not _net_problem("Invalid API key")


def test_env_datei(tmp_path, monkeypatch):
    f = tmp_path / "akari.env"
    f.write_text("# Kommentar\nAKARI_TEST_X=aus_datei\nAKARI_TEST_Y='zitiert'\n")
    monkeypatch.setenv("AKARI_ENV_FILE", str(f))
    monkeypatch.setenv("AKARI_TEST_Y", "echt")
    monkeypatch.delenv("AKARI_TEST_X", raising=False)
    C._load_env_file()
    assert os.environ["AKARI_TEST_X"] == "aus_datei" and os.environ["AKARI_TEST_Y"] == "echt"


# ------------------------------------------------------------------ Zusammenfassungen

ZF = {"titel": "Zusammenfassung OSI", "ueberblick": "Das OSI-Modell beschreibt Kommunikation in 7 Schichten → Überblick.",
      "abschnitte": [{"ueberschrift": "Schichten", "punkte": ["Schicht 1 bis 7", "Bitübertragung bis Anwendung"]}],
      "begriffe": [{"begriff": "OSI", "erklaerung": "Open Systems Interconnection"}],
      "merke": ["7 Schichten"], "fragen": [{"frage": "Wie viele Schichten?", "antwort": "7"}]}


def test_zusammenfassung_thema_und_fach(root, monkeypatch):
    from akari import claude_fill, settings, summary
    settings.set_backend("api")
    fake = FakeClient(ZF, ZF, dict(ZF, titel="Zusammenfassung ITS"))
    monkeypatch.setattr(claude_fill.anthropic, "Anthropic", lambda *a, **k: fake)
    t = root / "ITS/01_OSI"
    f = summary.summarize(t, log=print)
    assert f == t / "02_Zusammenfassung.pdf" and "Open Systems Interconnection" in pymupdf.open(f)[0].get_text()
    req = fake.requests[0]
    assert req["system"] == summary.SYSTEM and "Aufgabe 1: Was bedeutet OSI" in req["messages"][0]["content"]
    st = L.State().get(L.rel(f))
    assert st["zusammenfassung"] and st["art"] == "skript" and st["kosten"].endswith("$")
    # neu erstellen: gleiche Datei, alte Version gesichert, eigene Zusammenfassung nicht als Material
    assert summary.summarize(t, log=print) == f and not (t / "03_Zusammenfassung.pdf").exists()
    assert list((root / ".akari/backup").rglob("02_Zusammenfassung.pdf"))
    assert "<datei name=\"Zusammenfassung" not in fake.requests[1]["messages"][0]["content"]
    # Fach: nutzt die Themen-Zusammenfassung
    ff = summary.summarize(root / "ITS", log=print)
    assert ff == root / "ITS/00_Zusammenfassung/01_Zusammenfassung_ITS.pdf"
    assert "Thema OSI (Zusammenfassung)" in fake.requests[2]["messages"][0]["content"]
    tree = {x["name"]: x for x in L.tree(L.State())[0]["themen"]}
    assert any(d["zusammenfassung"] for d in tree["00_Zusammenfassung"]["dateien"])
    with pytest.raises(Exception):
        summary.summarize(root / "ITS/01_OSI/01_Altes_Blatt.pdf", log=print)


def test_zusammenfassung_abo_mit_dateien(root, fake_claude, monkeypatch):
    from akari import settings, summary
    settings.set_backend("abo")
    monkeypatch.setenv("FAKE_ZF", json.dumps(ZF))
    f = summary.summarize(root / "ITS/01_OSI", log=print)
    assert f.exists() and L.State().get(L.rel(f))["kosten"] == "Abo"
    call = json.loads(fake_claude.read_text().splitlines()[-1])
    assert "material_01.txt" in call["args"][call["args"].index("-p") + 1]


def test_zusammenfassung_api_endpunkt(root, monkeypatch):
    from fastapi.testclient import TestClient
    from akari import users, web
    u = users.create("anna", "geheim123", admin=True, root=root)
    started = []
    monkeypatch.setattr(web.Worker, "start", lambda self: None)
    app = web.create_app(watch=False)
    with TestClient(app) as c:
        c.cookies.set("akari_session", users.make_session(u))
        monkeypatch.setattr(web.Worker, "submit", lambda self, p, force=False, kind="ausfuellen", **k: started.append((p, kind)) or SimpleNamespace(to_dict=lambda: {"ok": 1}))
        assert c.post("/api/zusammenfassung", json={"rel": "ITS/01_OSI"}).status_code == 200
        assert c.post("/api/zusammenfassung", json={"rel": "ITS"}).status_code == 200
        assert c.post("/api/zusammenfassung", json={"rel": "ITS/01_OSI/01_Altes_Blatt.pdf"}).status_code == 400
    assert started == [(root / "ITS/01_OSI", "zusammenfassung"), (root / "ITS", "zusammenfassung")]


# ------------------------------------------------------------------ Löschen

def test_loeschen_und_wiederherstellen(root):
    from akari import trash
    from akari.claude_fill import Filler
    from akari.pipeline import fill_file
    p = root / "ITS/01_OSI/01_Altes_Blatt.pdf"
    fill_file(p, log=print, filler=Filler(log=print, client=FakeClient(PLAN, REVIEW_OK)))
    filled = next(root.rglob("*_ausgefuellt.pdf"))
    orig = root / "ITS/Originale/01_OSI/01_Altes_Blatt.pdf"
    assert orig.exists() and L.State().get(L.rel(filled))
    r = trash.delete(filled)
    assert not filled.exists() and not orig.exists() and not L.State().get(L.rel(filled))
    assert sorted(r["pfade"]) == sorted([L.rel(filled), L.rel(orig)])
    assert not (root / "ITS/01_OSI").exists()                       # leeres Thema aufgeräumt
    assert (root / ".akari/papierkorb" / r["id"] / "dateien" / L.rel(filled)).exists()
    trash.restore(r["id"])
    assert filled.exists() and orig.exists() and L.State().get(L.rel(filled))["status"] == "ausgefuellt"
    assert not (root / ".akari/papierkorb" / r["id"]).exists()
    with pytest.raises(ValueError):
        trash.restore(r["id"])
    with pytest.raises(ValueError):
        trash.delete(root / "ITS")                                   # ganzes Fach nicht
    with pytest.raises(ValueError):
        trash.delete(filled, busy={L.rel(filled)})                   # läuft gerade


def test_loeschen_api(root, monkeypatch):
    from fastapi.testclient import TestClient
    from akari import users, web
    u = users.create("anna", "geheim123", admin=True, root=root)
    monkeypatch.setattr(web.Worker, "start", lambda self: None)
    with TestClient(web.create_app(watch=False)) as c:
        c.cookies.set("akari_session", users.make_session(u))
        r = c.post("/api/loeschen", json={"rel": "ITS/01_OSI/01_Altes_Blatt.pdf"})
        assert r.status_code == 200 and not (root / "ITS/01_OSI/01_Altes_Blatt.pdf").exists()
        assert c.post("/api/loeschen", json={"rel": "../etwas"}).status_code in (400, 403, 404)
        assert c.post("/api/loeschen", json={"rel": ".akari"}).status_code in (400, 403, 404)
        assert c.post("/api/wiederherstellen", json={"id": r.json()["id"]}).status_code == 200
        assert (root / "ITS/01_OSI/01_Altes_Blatt.pdf").exists()
        assert c.post("/api/wiederherstellen", json={"id": "../../x"}).status_code == 400
