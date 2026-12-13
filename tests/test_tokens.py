"""Token-Sparen: Prüfrunde ohne Plan-Kontext, nur Korrekturen statt kompletter Liste, schlankere Layoutliste."""
import base64

import pymupdf

from akari import config as C
from tests.test_akari import ITEMS, PLAN, REVIEW_OK, FakeClient, filler, make_sheet, root  # noqa: F401

SHEET = "ITS/01_OSI/01_Altes_Blatt.pdf"


def _texts(req):
    return [c["text"] for c in req["messages"][0]["content"] if c["type"] == "text"]


def _width(img):
    return pymupdf.Pixmap(base64.b64decode(img["source"]["data"])).width


def test_review_gets_fresh_small_context(root):
    from akari.claude_fill import Filler
    client = FakeClient(PLAN, REVIEW_OK)
    Filler(log=print, client=client).fill(str(root / SHEET), str(root / "out.pdf"), "x")
    plan, review = client.requests
    assert len(review["messages"]) == 1                               # kein Plan-Verlauf, keine Plan-Bilder
    assert not any("=== Seite" in t for t in _texts(review))          # keine Layoutliste
    imgs = [c for c in review["messages"][0]["content"] if c["type"] == "image"]
    assert len(imgs) == 1                                              # nur Seite 1, nicht das Lösungsblatt
    assert review["output_config"]["effort"] == C.REVIEW_EFFORT != plan["output_config"]["effort"]
    prompt = _texts(review)[-1]
    assert "1. S1 lines 60,110,500,130 10 20 left: Open Systems Interconnection" in prompt and "3. S1 text" in prompt
    # Prüfbild mit niedrigerer Auflösung als das Planbild
    plan_img = next(c for c in plan["messages"][0]["content"] if c["type"] == "image")
    assert _width(imgs[0]) < _width(plan_img)


def test_review_corrections_only_touch_named_items(root):
    new = dict(ITEMS[2], text="Schichten 1–7 (korrigiert)")
    fix = dict(REVIEW_OK, all_ok=False, problems=["Kasten"], remove=[3], items=[new])
    res = filler(PLAN, fix).fill(str(root / SHEET), str(root / "out.pdf"), "x")
    assert [it.text for it in res.items] == [ITEMS[0]["text"], "", "Schichten 1–7 (korrigiert)"]
    assert len(res.appendix) == 1 and res.notes == "Alles beantwortet."  # Lösungsblatt/Notizen unverändert
    assert res.rounds == 1                                             # nur eine Prüfrunde (VERIFY_ROUNDS=1)
    with pymupdf.open(root / "out.pdf") as d:
        assert "(korrigiert)" in d[0].get_text()


def test_review_cannot_wipe_all_answers(root):
    bad = dict(REVIEW_OK, all_ok=False, problems=["x"], remove=[1, 2, 3, 99])
    res = filler(PLAN, bad).fill(str(root / SHEET), str(root / "out.pdf"), "x")
    assert len(res.items) == 3


def test_item_list_keeps_text_exactly():
    from akari.claude_fill import FillResult
    res = FillResult(True, "")
    res.set_answers({"items": [dict(ITEMS[0], text="Angriffe auf die NATO:"), ITEMS[1]], "appendix": []})
    assert res.item_list().splitlines() == ["1. S1 lines 60,110,500,130 10 20 left: Angriffe auf die NATO:",
                                            "2. S1 cross 60,160,70,170 9 0 left"]


def test_layout_lines_are_short(tmp_path):
    from akari.pdflayout import MAX_ITEMS, page_layout
    p = tmp_path / "lang.pdf"
    make_sheet(p, "Aufgabe " + "sehr lange Zeile " * 20)
    with pymupdf.open(p) as d:
        first = next(ln for ln in page_layout(d[0]).splitlines() if ln.startswith("T "))
    assert first.split(": ", 1)[1] == ("Aufgabe " + "sehr lange Zeile " * 20)[:80] and "b=" in first
    assert MAX_ITEMS <= 150
