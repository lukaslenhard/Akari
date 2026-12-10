"""Regressionstests für Fehler in Pipeline, Ausfüllen, Layout, Renderer und Viewer."""
import re
import tempfile

import anthropic
import httpx
import pymupdf
import pytest

from akari import config as C
from akari import library as L
from tests.test_akari import ITEMS, PLAN, REVIEW_OK, FakeClient, FakeStream, filler, make_sheet, root  # noqa: F401

SHEET = "ITS/01_OSI/01_Altes_Blatt.pdf"
_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _visual(page):
    """Seite so normalisieren, wie sie angezeigt wird (Drehung in den Inhalt übernommen)."""
    page.remove_rotation()
    return page


# ------------------------------------------------------------ 1: gedrehte Seiten

class LayoutClient(FakeClient):
    """Plant einen Texteintrag genau in den Kasten, den die Layoutliste meldet."""

    def _stream(self, **kw):
        self.requests.append(kw)
        if len(self.requests) > 1:
            return FakeStream(REVIEW_OK)
        layout = "\n".join(c["text"] for c in kw["messages"][0]["content"] if c["type"] == "text")
        x0, y0, x1, y1 = map(float, re.search(r"^R (\d+),(\d+),(\d+),(\d+)$", layout, re.M).groups())
        self.box = pymupdf.Rect(x0, y0, x1, y1)
        item = {"page": 1, "kind": "text", "x0": x0 + 2, "y0": y0 + 2, "x1": x1 - 2, "y1": y1 - 2,
                "text": "ANTWORT", "font_size": 9, "align": "left", "line_spacing": 0}
        return FakeStream({"is_worksheet": True, "reason": "x", "items": [item], "appendix": [], "notes": ""})


def _rotated_sheet(path):
    make_sheet(path)
    d = pymupdf.open(path)
    d[0].set_rotation(90)
    d.saveIncr()
    d.close()


def test_rotated_page_answer_lands_in_box(tmp_path):
    from akari.claude_fill import Filler
    src, dst = tmp_path / "rot.pdf", tmp_path / "out.pdf"
    _rotated_sheet(src)
    client = LayoutClient()
    Filler(log=print, client=client).fill(str(src), str(dst), "rot.pdf")
    with pymupdf.open(src) as d:  # erwartete Lage des Kastens auf der angezeigten Seite
        box = _visual(d[0]).get_drawings()[-1]["rect"]
    assert pymupdf.Rect(client.box) == box  # Layoutliste nennt Kasten in Anzeige-Koordinaten
    with pymupdf.open(dst) as d:
        hits = _visual(d[0]).search_for("ANTWORT")
    assert hits and box.contains(hits[0])


def test_rotated_page_grid_png_matches_layout(tmp_path):
    from akari.pdflayout import page_layout, page_png
    src = tmp_path / "rot.pdf"
    _rotated_sheet(src)
    with pymupdf.open(src) as d:
        lay = page_layout(d[0])
        pix = pymupdf.Pixmap(page_png(d, 0, dpi=72, grid=False))
    x0, y0, x1, y1 = map(int, re.search(r"^R (\d+),(\d+),(\d+),(\d+)$", lay, re.M).groups())
    assert (pix.width, pix.height) == (842, 595)
    # linker Rand des gemeldeten Kastens ist im Bild dunkel
    assert max(pix.pixel(x0, (y0 + y1) // 2)) < 200  # 1-pt-Linie, kantengeglättet


# ------------------------------------------------------------ 2 + 5: Rückfall nur bei Planungsfehlern

class ErrClient(FakeClient):
    """Liefert die Payloads, wirft aber beim n-ten Aufruf den Fehler exc."""

    def __init__(self, fail_at, exc, *payloads):
        super().__init__(*payloads)
        self.fail_at, self.exc = fail_at, exc

    def _stream(self, **kw):
        self.requests.append(kw)
        if len(self.requests) == self.fail_at:
            raise self.exc
        return FakeStream(self.payloads.pop(0))


def test_review_failure_keeps_rendered_result(root):
    from akari.claude_fill import Filler
    client = ErrClient(2, anthropic.APIConnectionError(request=_REQ), PLAN)
    f = Filler(log=print, client=client)
    f.order = ["api", "abo"]  # Abo würde bei einem Rückfall erneut planen (und hier scheitern)
    dst = root / "out.pdf"
    res = f.fill(str(root / SHEET), str(dst), "x")
    assert dst.exists() and len(res.items) == 3 and len(client.requests) == 2
    assert "Verbindung" in res.unverified  # Hinweis „⚠ Nicht geprüft“ setzt fill_file daraus


def test_streaming_api_error_becomes_fillerror(root):
    from akari.claude_fill import FillError, Filler
    client = ErrClient(1, anthropic.APIError("stream abgebrochen", _REQ, body=None))
    with pytest.raises(FillError):
        Filler(log=print, client=client).fill(str(root / SHEET), str(root / "out.pdf"), "x")


# ------------------------------------------------------------ 4: leere Korrekturliste

def test_review_with_empty_items_keeps_answers(root):
    bad = dict(REVIEW_OK, all_ok=False, problems=["irgendwas"])
    dst = root / "out.pdf"
    res = filler(PLAN, bad, REVIEW_OK).fill(str(root / SHEET), str(dst), "x")
    assert len(res.items) == 3 and len(res.appendix) == 1
    with pymupdf.open(dst) as d:
        assert "Open Systems Interconnection" in d[0].get_text()


# ------------------------------------------------------------ 3 + 8: fill_file

@pytest.fixture
def tmpdirs(tmp_path, monkeypatch):
    t = tmp_path / "systemtmp"
    t.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(t))
    return t


def test_fill_file_leaves_no_temp_dirs(root, tmpdirs, monkeypatch):
    from akari.pipeline import fill_file
    from tests.test_akari import NO_SHEET

    def fake_convert(p, outdir=None):  # wie das echte convert_to_pdf
        outdir = outdir or __import__("pathlib").Path(tempfile.mkdtemp(prefix="akari-"))
        outdir.mkdir(parents=True, exist_ok=True)
        make_sheet(outdir / (p.stem + ".pdf"))
        return outdir / (p.stem + ".pdf")
    monkeypatch.setattr(L, "convert_to_pdf", fake_convert)
    doc = root / "ITS/01_OSI/Blatt.docx"
    doc.write_bytes(b"x")
    assert fill_file(doc, filler=filler(NO_SHEET)) == "kein_arbeitsblatt"
    assert fill_file(root / SHEET, filler=filler(PLAN, REVIEW_OK)) == "ausgefuellt"
    with pytest.raises(Exception):
        fill_file(doc, filler=filler())  # FakeClient ohne Antworten → Fehler
    assert list(tmpdirs.iterdir()) == []


def test_move_failure_does_not_mark_filled_file_failed(root, monkeypatch):
    from akari.pipeline import fill_file, target_for

    def boom(p):
        raise OSError("Platte voll")
    monkeypatch.setattr(L, "move_to_originale", boom)
    src = root / SHEET
    dst, _ = target_for(src)
    assert fill_file(src, filler=filler(PLAN, REVIEW_OK)) == "ausgefuellt"
    st = L.State()
    assert dst.exists() and st.get(L.rel(dst))["status"] == "ausgefuellt"
    assert (st.get(L.rel(src)) or {}).get("status") != "fehler"


# ------------------------------------------------------------ 6: offene Dokumente

def test_documents_closed_on_errors(root, monkeypatch):
    from akari import claude_fill, render
    from akari.claude_fill import FillError, Filler
    opened = []
    real_open = pymupdf.open

    def spy(*a, **k):
        d = real_open(*a, **k)
        opened.append(d)
        return d
    monkeypatch.setattr(pymupdf, "open", spy)
    monkeypatch.setattr(claude_fill, "MAX_PAGES", 0)
    with pytest.raises(FillError):
        Filler(log=print, client=FakeClient()).fill(str(root / SHEET), str(root / "o.pdf"), "x")
    monkeypatch.setattr(render.Renderer, "apply", lambda self, items: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        render.render(str(root / SHEET), str(root / "o.pdf"), [], [])
    monkeypatch.setattr(pymupdf.Page, "get_pixmap", lambda *a, **k: 1 / 0)
    with real_open(root / SHEET) as d, pytest.raises(ZeroDivisionError):
        claude_fill.page_png(d, 0)
    assert len(opened) == 3 and all(d.is_closed for d in opened)


# ------------------------------------------------------------ 7: Viewer-Cache

def test_viewer_concurrent_render_same_page(root, monkeypatch):
    from akari import viewer
    real_save = pymupdf.Pixmap.save
    calls = []

    def save(self, path, *a, **k):
        real_save(self, path, *a, **k)
        calls.append(path)
        if len(calls) == 1:  # zweite Anfrage für dieselbe Seite läuft dazwischen durch
            viewer.render(root / SHEET, 0, 400)
    monkeypatch.setattr(pymupdf.Pixmap, "save", save)
    out = viewer.render(root / SHEET, 0, 400)
    assert out.exists() and len(calls) == 2
    assert not list(out.parent.glob("*.tmp*"))
