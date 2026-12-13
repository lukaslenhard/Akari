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
REVIEW_OK = {"all_ok": True, "problems": [], "remove": [], "items": [], "appendix_changed": False, "appendix": []}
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
    (root / "Eingang").mkdir()  # legt der Desktop-Start (mit Überwachung) an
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
    fixed = dict(REVIEW_OK, all_ok=False, problems=["zu klein"], remove=[2, 3], appendix_changed=True)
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
    assert "geheim123" not in (C.DATA / "users.json").read_text()
    assert oct((C.DATA / "users.json").stat().st_mode)[-3:] == "600"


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
msg = json.loads(sys.stdin.readline())["message"]["content"]
log = pathlib.Path(os.environ["FAKE_LOG"])
with log.open("a") as f:
    f.write(json.dumps({"args": a, "cwd": os.getcwd(), "key": "ANTHROPIC_API_KEY" in os.environ,
                        "images": sum(isinstance(c, dict) and c["type"] == "image" for c in msg)}) + "\n")
if os.environ.get("FAKE_FAIL"):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Claude AI usage limit reached"}))
    sys.exit(1)
schema = json.loads(a[a.index("--json-schema") + 1])
props = schema["properties"]
cwd = pathlib.Path(os.getcwd())
if "ueberblick" in props:
    assert a[a.index("--tools") + 1] == "" and isinstance(msg, str) and '<datei name="' in msg  # Material per stdin
    out = json.loads(os.environ["FAKE_ZF"])
elif "thema" in props:
    assert a[a.index("--tools") + 1] == ""
    out = json.loads(os.environ["FAKE_EIN"])
elif "all_ok" in props:
    assert "Bisherige Einträge" in msg[-1]["text"]
    out = {"all_ok": True, "problems": [], "remove": [], "items": [], "appendix_changed": False, "appendix": []}
else:
    assert "=== Seite 1" in msg[0]["text"] and msg[1]["type"] == "image"
    out = json.loads(os.environ["FAKE_PLAN"])
print(json.dumps({"type": "system", "subtype": "init"}))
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
    assert not any("--resume" in c["args"] for c in calls)            # Prüfrunde ohne den Plan-Kontext
    assert [c["images"] for c in calls] == [0, 1, 1]                  # Bilder direkt in der Nachricht, ohne Read
    assert all(c["args"][c["args"].index("--tools") + 1] == "" for c in calls)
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
    assert settings.backend_order() == ["api"] and (C.DATA / "settings.json").exists()
    with pytest.raises(ValueError):
        settings.set_backend("quatsch")
    monkeypatch.setattr(C, "BACKEND", "abo")
    assert settings.get_backend() == "abo"


FAKE_SETUP_TOKEN = r'''#!/usr/bin/env python3
import sys, os
assert sys.argv[1:] == ["setup-token"], sys.argv
assert "CLAUDE_CODE_OAUTH_TOKEN" not in os.environ and "ANTHROPIC_API_KEY" not in os.environ
sys.stdout.write("\x1b[1mWelcome\x1b[22m\r\nBrowser didn't open? Use the URL below\r\n\r\n"
                 "https://claude.ai/oauth/authorize?code=true&state=abc123\r\n\r\nPaste\x1b[1Ccode\x1b[1Chere\r\n> ")
sys.stdout.flush()
code = sys.stdin.readline().strip()
if code != "GOOD#CODE":
    sys.stdout.write("\r\nOAuth error: Invalid code\r\n"); sys.stdout.flush(); sys.exit(1)
sys.stdout.write("\r\n\x1b[32m✓ Long-lived authentication token created:\x1b[39m\r\nsk-ant-oat01-" + "x" * 40 + "\r\n")
sys.stdout.flush()
import time; time.sleep(30)
'''


def test_claude_login(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from akari import config as C, claude_fill, claude_login, settings
    from akari.web import create_app
    exe = tmp_path / "claude"
    exe.write_text(FAKE_SETUP_TOKEN); exe.chmod(0o755)
    monkeypatch.setattr(C, "CLAUDE_BIN", str(exe))
    monkeypatch.setattr(C, "ROOT", tmp_path / "ablage")
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setattr(settings.Path, "home", lambda: tmp_path)
    with TestClient(create_app(watch=False)) as c:
        c.post("/setup", data={"name": "lukas", "passwort": "akari-test-1"}, follow_redirects=False)
        s = c.get("/api/claude").json()
        assert s["abo"] and not s["abo_token"] and not s["abo_login"] and not s["api_key"]
        # falscher Code → Fehler, nichts gespeichert
        assert c.post("/api/claude/abo/start").json()["url"] == "https://claude.ai/oauth/authorize?code=true&state=abc123"
        r = c.post("/api/claude/abo/code", json={"code": "nope"})
        assert r.status_code == 400 and "Invalid code" in r.json()["detail"]
        assert claude_login.oauth_token() is None
        # richtiger Code → Token gespeichert, nur für den Dienst lesbar, nie im Browser
        c.post("/api/claude/abo/start")
        r = c.post("/api/claude/abo/code", json={"code": "GOOD#CODE"})
        assert r.status_code == 200, r.text
        assert r.json()["abo_token"] and r.json()["abo_login"] and "sk-ant" not in r.text
        assert claude_login.oauth_token() == "sk-ant-oat01-" + "x" * 40
        assert (C.DATA / "claude.json").stat().st_mode & 0o777 == 0o600
        # API-Key
        assert c.post("/api/claude/api", json={"key": "kaputt"}).status_code == 400
        r = c.post("/api/claude/api", json={"key": "sk-ant-api03-" + "k" * 40})
        assert r.json()["api_key"] and r.json()["api_key_ende"] == "kkkk" and "sk-ant" not in r.text
        assert settings.api_available()
        seen = {}
        monkeypatch.setattr(claude_fill.anthropic, "Anthropic", lambda **kw: seen.update(kw) or object())
        claude_fill.ApiBackend()
        assert seen == {"api_key": "sk-ant-api03-" + "k" * 40}
        # Abo-Backend bekommt das Token
        captured = {}
        def fake_run(cmd, env, **kw):
            captured.update(env)
            raise claude_fill.subprocess.TimeoutExpired(cmd, 1)
        monkeypatch.setattr(claude_fill.subprocess, "run", fake_run)
        try:
            claude_fill.AboBackend()._run("x", {}, claude_fill.FillResult(True, ""))
        except claude_fill.FillError:
            pass
        assert captured["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-" + "x" * 40
        # entfernen, nur Admins
        assert not c.delete("/api/claude/abo").json()["abo_token"]
        assert not c.delete("/api/claude/api").json()["api_key"]
        c.post("/api/users", json={"name": "max", "passwort": "max-pw-12345"})
        c.post("/logout")
        _login(c, "max", "max-pw-12345")
        assert c.get("/api/claude").status_code == 403
        assert c.post("/api/claude/abo/start").status_code == 403


def test_upload_limits(root, monkeypatch, tmp_path):
    import io, zipfile
    from akari import config as C, inbox, library as L
    assert C.MAX_UPLOAD_MB == 1024 and C.mb_text(1024) == "1 GB" and C.mb_text(150) == "150 MB"
    monkeypatch.setattr(inbox, "_suggest", lambda *a, **k: None)
    with L.use_root(root):
        # Datei über dem Limit → abgelehnt, nichts bleibt liegen
        monkeypatch.setattr(C, "MAX_UPLOAD_MB", 1)
        with pytest.raises(ValueError, match=r"zu groß \(max\. 1 MB\)"):
            inbox.add("gross.pdf", io.BytesIO(b"x" * (1024 * 1024 + 1)))
        assert not any(inbox._dir().iterdir()) if inbox._dir().exists() else True
        assert len(inbox.add("ok.pdf", io.BytesIO(b"x" * (1024 * 1024)))) == 1
        # ZIP-Bombe: klein gepackt, entpackt über der Grenze → abgelehnt und aufgeräumt
        monkeypatch.setattr(C, "MAX_UPLOAD_MB", 1024)
        monkeypatch.setattr(C, "MAX_UNZIP_MB", 2)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("a.txt", b"0" * (3 * 1024 * 1024))
        before = set(inbox._dir().iterdir())
        with pytest.raises(ValueError, match="entpackt größer als 2 MB"):
            inbox.add("bombe.zip", io.BytesIO(buf.getvalue()))
        assert set(inbox._dir().iterdir()) == before


def test_ablagen_ordner(tmp_path, monkeypatch):
    from akari import config as C, users
    assert users.default_root("max") == C.DATA / "ablagen" / "max"
    monkeypatch.setattr(C, "ABLAGEN", str(tmp_path / "hdd"))
    u = users.create("max", "max-pw-12345")
    assert u.root == tmp_path / "hdd" / "max" and u.root.is_dir()


def test_login_bremse_und_secure_cookie(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from akari import config as C
    from akari.web import create_app
    monkeypatch.setattr(C, "ROOT", tmp_path / "ablage")
    monkeypatch.setattr(C, "TRUSTED_PROXIES", {"testclient"})  # TestClient spielt den Cloudflare-Tunnel
    with TestClient(create_app(watch=False)) as c:
        r = c.post("/setup", data={"name": "lukas", "passwort": "akari-test-1"}, follow_redirects=False)
        assert "secure" not in r.headers["set-cookie"].lower()  # http im Heimnetz
        c.post("/logout"); c.cookies.clear()
        a = {"cf-connecting-ip": "203.0.113.7"}
        for _ in range(5):
            r = c.post("/login", data={"name": "lukas", "passwort": "falsch!!"}, headers=a, follow_redirects=False)
            assert r.headers["location"] == "/login?falsch=1"
        # jetzt gesperrt – auch mit richtigem Passwort
        r = c.post("/login", data={"name": "lukas", "passwort": "akari-test-1"}, headers=a, follow_redirects=False)
        assert r.headers["location"] == "/login?gesperrt=1" and "set-cookie" not in r.headers
        # andere IP über den Tunnel (HTTPS): darf, Cookie ist Secure
        b = {"cf-connecting-ip": "198.51.100.9", "x-forwarded-proto": "https"}
        r = c.post("/login", data={"name": "lukas", "passwort": "akari-test-1"}, headers=b, follow_redirects=False)
        assert r.headers["location"] == "/" and "secure" in r.headers["set-cookie"].lower()
        # nach Ablauf des Fensters wieder frei
        th = c.app.state.throttle
        for k in th.fails:
            th.fails[k] = [t - 16 * 60 for t in th.fails[k]]
        r = c.post("/login", data={"name": "lukas", "passwort": "akari-test-1"}, headers=a, follow_redirects=False)
        assert r.headers["location"] == "/"


def test_upload_in_stuecken(root, monkeypatch):
    import io
    from akari import config as C, inbox, library as L
    monkeypatch.setattr(inbox, "_suggest", lambda *a, **k: None)
    data = os.urandom(3 * 1000 + 17)
    parts = [data[0:1000], data[1000:2000], data[2000:]]
    uid = "ab" * 16
    with L.use_root(root):
        assert inbox.add_chunk(uid, 0, 3, "gross.pdf", io.BytesIO(parts[0])) is None
        # falsche Reihenfolge → abgebrochen
        with pytest.raises(ValueError, match="unterbrochen"):
            inbox.add_chunk(uid, 2, 3, "gross.pdf", io.BytesIO(parts[2]))
        assert inbox.add_chunk(uid, 1, 3, "gross.pdf", io.BytesIO(parts[1])) is None
        items = inbox.add_chunk(uid, 2, 3, "gross.pdf", io.BytesIO(parts[2]))
        assert len(items) == 1 and items[0]["name"] == "gross.pdf"
        d = inbox._dir() / items[0]["id"]
        assert (d / "inhalt" / "gross.pdf").read_bytes() == data
        assert not any(inbox._parts().iterdir())  # Stücke aufgeräumt
        # Limit gilt für die ganze Datei, nicht pro Stück
        monkeypatch.setattr(C, "MAX_UPLOAD_MB", 1)
        mb = b"x" * (600 * 1024)
        assert inbox.add_chunk("cd" * 16, 0, 2, "zu.pdf", io.BytesIO(mb)) is None
        with pytest.raises(ValueError, match=r"zu groß \(max\. 1 MB\)"):
            inbox.add_chunk("cd" * 16, 1, 2, "zu.pdf", io.BytesIO(mb))
        assert not any(inbox._parts().iterdir())
        for bad in ("../../etc", "XYZ", ""):
            with pytest.raises(ValueError, match="Upload-ID"):
                inbox.add_chunk(bad, 0, 1, "a.pdf", io.BytesIO(b"a"))
        # mitten im Upload ohne Anfang → Fehler statt halber Datei
        with pytest.raises(ValueError, match="unterbrochen"):
            inbox.add_chunk("ef" * 16, 1, 2, "a.pdf", io.BytesIO(b"a"))


def test_upload_in_stuecken_web(root, monkeypatch):
    from fastapi.testclient import TestClient
    from akari import inbox
    from akari.web import create_app
    monkeypatch.setattr(inbox, "_suggest", lambda *a, **k: None)
    with TestClient(create_app(watch=False)) as c:
        c.post("/setup", data={"name": "lukas", "passwort": "akari-test-1"}, follow_redirects=False)
        data = os.urandom(2500)
        for i, (a, b) in enumerate([(0, 1000), (1000, 2000), (2000, 2500)]):
            r = c.post("/api/neu/stueck", files={"datei": ("blatt.pdf", data[a:b])},
                       data={"id": "0f" * 16, "index": i, "total": 3, "name": "blatt.pdf"})
            assert r.status_code == 200, r.text
            assert r.json()["fertig"] == (i == 2)
        assert r.json()["items"][0]["name"] == "blatt.pdf"
        r = c.post("/api/neu/stueck", files={"datei": ("x.pdf", b"x")}, data={"id": "nope", "index": 0, "total": 1, "name": "x.pdf"})
        assert r.status_code == 400


def _schul_zip(root) -> bytes:
    """Nachbau eines Schulordner-Exports: Vorlagen/<Fach>/<Thema>/…, Software, leerer Ordner, Projekt."""
    import io
    src = root / "tmp.pdf"; make_sheet(src, "Aufgabe 1: Erkläre WLAN")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(src, "Vorlagen/EN/Letter writing AB.pdf")
        z.write(src, "Vorlagen/EN/Trade Fairs.pdf")
        z.write(src, "Vorlagen/LF9_ITS/02_WLAN/ITS11_LF9_LS2_WLAN_Sz.pdf")
        z.writestr("Vorlagen/LF9_ITS/02_WLAN/Packet_Tracer_setup.exe", b"MZ\x90\x00binary")
        z.writestr("Vorlagen/LF9_ITS/02_WLAN/Wlan_Accesspoint_01.pkt", b"\x00pkt")
        z.writestr("Vorlagen/LF9_ITS/02_WLAN/Thumbs.db", b"junk")
        z.writestr("Vorlagen/Deutsch/KI_Prompten/", b"")
        z.writestr("Vorlagen/LF9_ITS/Webprojekt/package.json", b"{}")
        z.writestr("Vorlagen/LF9_ITS/Webprojekt/src/index.js", b"console.log(1)")
    src.unlink()
    return buf.getvalue()


def _gruppe(*eintraege):
    return {"dateien": [dict(vs(**kw), nr=i) for i, kw in enumerate(eintraege, 1)]}


def _warte_inbox(timeout=10):
    from akari import inbox
    end = time.time() + timeout
    while time.time() < end:
        if not any(i["status"] == "analysiert" for i in inbox.listing()):
            return inbox.listing()
        time.sleep(0.05)
    raise AssertionError("Vorschläge nicht fertig")


def test_zip_automatisch_einsortieren(root):
    import io
    from akari import inbox
    client = FakeClient(
        # 1. Anfrage: Ordner EN
        _gruppe(dict(fach="Englisch", thema="Business Letters", neu=True, art="arbeitsblatt", titel="Letter writing"),
                dict(fach="Englisch", thema="Business Letters", neu=True, art="skript", titel="Trade Fairs")),
        # 2. Anfrage: Ordner LF9_ITS/02_WLAN
        _gruppe(dict(fach="ITS", thema="WLAN", neu=True, art="arbeitsblatt", titel="LS2 WLAN Erweiterung"),
                dict(fach="ITS", thema="WLAN", neu=True, art="material", titel="Packet Tracer Setup"),
                dict(fach="ITS", thema="WLAN", neu=True, art="material", titel="Accesspoint Simulation")),
        # 3. Anfrage: Ordner LF9_ITS (enthält das Projekt als eine Einheit)
        _gruppe(dict(fach="ITS", thema="Webprojekt", neu=True, art="material", titel="Webprojekt")))
    with L.use_root(root):
        items = inbox.add("download.zip", io.BytesIO(_schul_zip(root)), vorschlag_client=client, auto=True)
        # jede Datei einzeln, Projekt zusammen, Thumbs.db und leere Ordner nicht
        assert sorted(i["herkunft"] for i in items) == [
            "EN/Letter writing AB.pdf", "EN/Trade Fairs.pdf", "LF9_ITS/02_WLAN/ITS11_LF9_LS2_WLAN_Sz.pdf",
            "LF9_ITS/02_WLAN/Packet_Tracer_setup.exe", "LF9_ITS/02_WLAN/Wlan_Accesspoint_01.pkt", "LF9_ITS/Webprojekt"]
        rest = _warte_inbox(); assert rest == [], [(i["name"], i["fehler"]) for i in rest]
        log = inbox.auto_log()
        assert len(log) == 6 and inbox.auto_log() == []
    # eine Anfrage pro Ordner; Ordnerpfad und frühere Entscheidungen gehen mit
    assert len(client.requests) == 3
    prompts = [str(r["messages"][0]["content"]) for r in client.requests]
    assert "„EN“" in prompts[0] and "„LF9_ITS/02_WLAN“" in prompts[1] and "„LF9_ITS“" in prompts[2]
    assert "Ordner „EN“ → Fach „Englisch“, Thema „Business Letters“" in prompts[1]
    assert "Ordner „LF9_ITS/02_WLAN“ → Fach „ITS“, Thema" in prompts[2]
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and ".akari" not in p.parts)
    assert "Englisch/01_Business_Letters/01_Letter_writing.pdf" in files
    assert any(f.startswith("ITS/02_WLAN/") and f.endswith(".exe") for f in files)
    assert any(f.startswith("ITS/02_WLAN/") and f.endswith(".pkt") for f in files)
    assert any(f.startswith("ITS/") and f.endswith("index.js") for f in files)  # Projekt als Ordner abgelegt


def test_zip_ohne_automatik_und_fehlende_antwort(root):
    import io
    from akari import inbox
    client = FakeClient(
        _gruppe(dict(fach="Englisch", thema="Letters", neu=True, art="skript", titel="Letter")),  # 2. Datei fehlt
        _gruppe(*[dict(fach="ITS", thema="WLAN", neu=True, art="material", titel=f"T{i}") for i in range(3)]),
        _gruppe(dict(fach="ITS", thema="Webprojekt", neu=True, art="material", titel="Webprojekt")))
    with L.use_root(root):
        inbox.add("download.zip", io.BytesIO(_schul_zip(root)), vorschlag_client=client, auto=False)
        items = _warte_inbox()
        st = sorted(i["status"] for i in items)
        assert st == ["bereit"] * 5 + ["fehler"]  # nichts abgelegt, eine Datei ohne Vorschlag
        assert inbox.auto_log() == []
        assert not (root / "Englisch").exists()


def test_zip_tiefe_unterordner_eine_gruppe(root):
    import io
    from akari import inbox
    src = root / "tmp.pdf"; make_sheet(src, "SQL")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in ("EN/e.pdf", "LF8/02_sql/a.pdf", "LF8/02_sql/DQL/b.pdf", "LF8/02_sql/DQL/SQL5_Group By/c.pdf",
                  "LF8/02_sql/DQL/old/d.pdf"):
            z.write(src, n)
    src.unlink()
    client = FakeClient(_gruppe(dict(fach="Englisch", thema="Letters", neu=True, art="skript", titel="E")),
                        _gruppe(*[dict(fach="ITS", thema="SQL", neu=True, art="skript", titel=f"T{i}") for i in range(4)]))
    with L.use_root(root):
        inbox.add("sql.zip", io.BytesIO(buf.getvalue()), vorschlag_client=client)
        assert [i["status"] for i in _warte_inbox()] == ["bereit"] * 5
    assert len(client.requests) == 2  # EN + alles unter LF8/02_sql in einer Anfrage
    prompt = str(client.requests[1]["messages"][0]["content"])
    assert "„LF8/02_sql“" in prompt and "„DQL/SQL5_Group By/c.pdf“" in prompt and "„DQL/old/d.pdf“" in prompt


def test_eingang_nur_mit_ueberwachung(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from akari import config as C
    from akari.web import create_app
    monkeypatch.setattr(C, "ROOT", tmp_path / "ablage")
    with TestClient(create_app(watch=False)) as c:  # Server: kein Eingang
        c.post("/setup", data={"name": "lukas", "passwort": "akari-test-1"}, follow_redirects=False)
        assert c.get("/api/me").json()["watch"] is False
    assert (tmp_path / "ablage").is_dir() and not (tmp_path / "ablage" / "Eingang").exists()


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


def test_zusammenfassung_abo_mit_material(root, fake_claude, monkeypatch):
    from akari import settings, summary
    settings.set_backend("abo")
    monkeypatch.setenv("FAKE_ZF", json.dumps(ZF))
    f = summary.summarize(root / "ITS/01_OSI", log=print)
    assert f.exists() and L.State().get(L.rel(f))["kosten"] == "Abo"
    call = json.loads(fake_claude.read_text().splitlines()[-1])
    assert "--input-format" in call["args"] and not call["images"]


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
