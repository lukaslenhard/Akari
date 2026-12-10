"""End-to-end-Tests ohne echte API: ein Fake-Client ersetzt die Claude API."""
import json
import shutil
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

from schulablage import config as C
from schulablage import library as L


def make_sheet(path: Path):
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((60, 80), "Aufgabe 1: Was bedeutet OSI?", fontsize=11)
    pg.draw_line((60, 110), (500, 110))
    pg.draw_line((60, 130), (500, 130))
    pg.insert_text((60, 170), "☐ richtig   ☐ falsch", fontsize=11, fontname="china-s")
    pg.draw_rect(pymupdf.Rect(60, 200, 300, 260))
    doc.save(path)


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "Berufsschule"
    (r / "2. Lehrjahr" / "ITS" / "01_OSI").mkdir(parents=True)
    make_sheet(r / "2. Lehrjahr" / "ITS" / "01_OSI" / "Altes Blatt.pdf")
    monkeypatch.setattr(C, "ROOT", r.resolve())
    L.State._inst = None
    yield r.resolve()
    L.State._inst = None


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
        return FakeStream(self.payloads.pop(0))


ITEMS = [
    {"page": 1, "kind": "lines", "x0": 60, "y0": 110, "x1": 500, "y1": 130, "text": "Open Systems Interconnection – Referenzmodell mit 7 Schichten für Netzwerkkommunikation.",
     "font_size": 10, "align": "left", "line_spacing": 20},
    {"page": 1, "kind": "cross", "x0": 60, "y0": 160, "x1": 70, "y1": 170, "text": "", "font_size": 9, "align": "left", "line_spacing": 0},
    {"page": 1, "kind": "text", "x0": 62, "y0": 202, "x1": 298, "y1": 258, "text": "Schicht 1 bis 7: Bitübertragung … Anwendung", "font_size": 9, "align": "left", "line_spacing": 0},
]
PLAN = {"is_worksheet": True, "reason": "Aufgaben mit Linien", "items": ITEMS,
        "appendix": [{"title": "Lösung zu Aufgabe 2", "text": "Ausführliche Lösung …"}], "notes": "Alles beantwortet."}
REVIEW_OK = {"all_ok": True, "problems": [], "items": [], "appendix": [], "notes": ""}


def test_layout_and_png(root):
    from schulablage.pdflayout import page_layout, page_png
    doc = pymupdf.open(root / "2. Lehrjahr/ITS/01_OSI/Altes Blatt.pdf")
    lay = page_layout(doc[0])
    assert "Aufgabe 1" in lay and "H y=110: 60-500" in lay and "R 60,200,300,260" in lay
    assert page_png(doc, 0, 80)[:4] == b"\x89PNG"


def test_baseline_and_pending(root):
    st = L.State()
    assert not st.initialized
    assert L.baseline(st) == 1
    assert L.pending(st) == []
    new = root / "2. Lehrjahr/ITS/01_OSI/Neu.pdf"
    make_sheet(new)
    assert L.pending(st) == [new]


def test_fill_pipeline(root):
    from schulablage.claude_fill import Filler
    from schulablage.pipeline import process
    L.baseline(L.State())
    new = root / "2. Lehrjahr/ITS/01_OSI/Neu.pdf"
    make_sheet(new)
    fake = FakeClient(PLAN, REVIEW_OK)
    res = process(new, log=print, filler=Filler(log=print, client=fake))
    assert res == "ausgefuellt"
    filled = root / "2. Lehrjahr/ITS/01_OSI/Neu_ausgefuellt.pdf"
    assert filled.exists() and not new.exists()
    assert (root / "2. Lehrjahr/ITS/Originale/01_OSI/Neu.pdf").exists()
    d = pymupdf.open(filled)
    assert len(d) == 2  # + Lösungsblatt
    assert "Open Systems Interconnection" in d[0].get_text() and "Lösung zu Aufgabe 2" in d[1].get_text()
    # Request-Aufbau
    req = fake.requests[0]
    assert req["model"] == C.MODEL and req["fallbacks"] == "default"
    assert req["output_config"]["format"]["type"] == "json_schema"
    kinds = [b["type"] for b in req["messages"][0]["content"]]
    assert kinds[:2] == ["text", "image"]
    rev = fake.requests[1]["messages"]
    assert [m["role"] for m in rev] == ["user", "assistant", "user"]
    # Übersicht kennt Paar + Hinweis
    docs = L.tree(L.State())[0]["faecher"][0]["docs"]
    neu = next(x for x in docs if x["name"] == "Neu")
    assert neu["status"] == "ausgefuellt" and neu["original"].endswith("Originale/01_OSI/Neu.pdf") and neu["note"] == "Alles beantwortet."


def test_review_correction_and_refill(root):
    from schulablage.claude_fill import Filler
    from schulablage.pipeline import process
    L.baseline(L.State())
    new = root / "2. Lehrjahr/ITS/01_OSI/Neu.pdf"
    make_sheet(new)
    fixed = dict(REVIEW_OK, all_ok=False, problems=["Kasten zu klein"], items=ITEMS[:1], appendix=[], notes="korrigiert")
    process(new, log=print, filler=Filler(log=print, client=FakeClient(PLAN, fixed, REVIEW_OK)))
    filled = root / "2. Lehrjahr/ITS/01_OSI/Neu_ausgefuellt.pdf"
    assert len(pymupdf.open(filled)) == 1
    # Neu ausfüllen aus Originale/ → alte Version ins Backup
    orig = root / "2. Lehrjahr/ITS/Originale/01_OSI/Neu.pdf"
    process(orig, log=print, force=True, filler=Filler(log=print, client=FakeClient(PLAN, REVIEW_OK)))
    assert len(pymupdf.open(filled)) == 2 and orig.exists()
    assert list((root / ".schulablage/backup").rglob("Neu_ausgefuellt.pdf"))


def test_not_a_worksheet(root):
    from schulablage.claude_fill import Filler
    from schulablage.pipeline import process
    L.baseline(L.State())
    info = root / "2. Lehrjahr/ITS/01_OSI/Info.pdf"
    make_sheet(info)
    plan = {"is_worksheet": False, "reason": "nur Infotext", "items": [], "appendix": [], "notes": ""}
    assert process(info, log=print, filler=Filler(log=print, client=FakeClient(plan))) == "kein_arbeitsblatt"
    assert info.exists() and L.State().get(L.rel(info))["status"] == "kein_arbeitsblatt"
    assert L.pending(L.State()) == []


def test_zip_safe_extract(root):
    zp = root / "2. Lehrjahr/ITS/paket.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("Blatt.pdf", b"%PDF-1.4")
        z.writestr("../../boese.txt", b"x")
        z.writestr("__MACOSX/._Blatt.pdf", b"x")
    files = L.extract_zip(zp)
    assert [f.name for f in files] == ["Blatt.pdf"] and files[0].parent.name == "paket"
    assert not (root.parent / "boese.txt").exists() and not (root / "boese.txt").exists()


def test_safe_path(root):
    with pytest.raises(ValueError):
        L.safe_path("../../etc/passwd")


def test_web(root, monkeypatch):
    from fastapi.testclient import TestClient
    from schulablage import pipeline
    from schulablage.claude_fill import Filler
    monkeypatch.setattr(pipeline, "Filler", lambda log: Filler(log=log, client=FakeClient(PLAN, REVIEW_OK)))
    from schulablage.web import create_app
    with TestClient(create_app(watch=False)) as c:
        t = c.get("/api/tree").json()
        assert t["lehrjahre"][0]["faecher"][0]["docs"][0]["status"] == "bestand"
        src = root / "x.pdf"; make_sheet(src)
        r = c.post("/api/upload", data={"lehrjahr": "2. Lehrjahr", "fach": "ITS", "ordner": "02_Neu"},
                   files={"files": ("Upload Blatt.pdf", src.read_bytes(), "application/pdf")})
        assert r.status_code == 200, r.text
        for _ in range(100):
            jobs = c.get("/api/jobs").json()
            if jobs[0]["status"] not in ("wartet", "läuft"):
                break
            time.sleep(0.1)
        assert jobs[0]["status"] == "ausgefuellt", jobs
        assert (root / "2. Lehrjahr/ITS/02_Neu/Upload Blatt_ausgefuellt.pdf").exists()
        assert c.get("/files/2. Lehrjahr/ITS/02_Neu/Upload Blatt_ausgefuellt.pdf").status_code == 200
        assert c.get("/files/../../etc/passwd").status_code == 404
        assert c.get("/files/.schulablage/state.json").status_code == 404
        bad = c.post("/api/upload", data={"lehrjahr": "2. Lehrjahr", "fach": "..", "ordner": ""},
                     files={"files": ("a.pdf", b"x", "application/pdf")})
        assert bad.status_code == 400
        assert "Schulablage" in c.get("/").text


def test_web_token(root, monkeypatch):
    from fastapi.testclient import TestClient
    from schulablage.web import create_app
    monkeypatch.setattr(C, "TOKEN", "geheim")
    with TestClient(create_app()) as c:
        assert c.get("/api/tree").status_code == 401
        assert c.get("/", follow_redirects=False).status_code == 307
        c.post("/login", data={"token": "geheim"})
        assert c.get("/api/tree").status_code == 200


def test_watcher(root):
    from schulablage.pipeline import Worker
    from schulablage import watch as W
    L.baseline(L.State())
    submitted = []
    w = Worker(); w.submit = lambda p, force=False: submitted.append(p)
    wt = W.Watcher(w, log=print)
    new = root / "2. Lehrjahr/ITS/01_OSI/Neu.pdf"; make_sheet(new)
    wt.scan(); assert submitted == []          # erst Größe merken
    import os; old = time.time() - 10; os.utime(new, (old, old))
    wt.scan(); wt.scan()
    assert submitted == [new]
