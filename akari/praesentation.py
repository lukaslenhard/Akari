"""Präsentationen: mit Claude erstellen (PPTX mit Sprechernotizen) und einen Vortrag vorbereiten (Lern-PDF).

Erstellen:  <Fach>/<NN_Thema>/NN_Präsentation_<Titel>.pptx   – aus den Dateien des Themas (+ eigene Vorgaben)
Vortrag:    neben der Präsentation NN_Vortrag_<Name>.pdf      – Stichpunkte und Sprechtext je Folie, Rückfragen, Tipps
Beide sind im Status als `generiert` markiert und fließen nicht wieder als Material in Zusammenfassungen ein.
"""
from __future__ import annotations

import html
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable

import pymupdf

from . import config as C
from . import library as L
from .claude_fill import FillError, ask_json
from .naming import display, next_number, numbered
from .summary import TOTAL, html_to_pdf, topic_material

SLIDE_SYSTEM = """Du erstellst Präsentationen für einen Berufsschüler (Fachinformatiker Systemintegration), z. B. für Referate.
Grundlage sind die mitgelieferten Unterrichtsmaterialien; wo sie nicht reichen, ergänze mit gesichertem Fachwissen, aber erfinde keine Zahlen, Zitate oder Quellen.
Folien: kurze Stichpunkte (max. 6 pro Folie, je höchstens ~12 Wörter), keine ganzen Sätze, keine Markdown-Zeichen. Der ausführliche Text gehört in die Sprechernotizen (2–5 Sätze, so wie man es frei vorträgt).
Sprache: Deutsch (bei Englisch-Unterricht Englisch). Antworte ausschließlich mit dem verlangten JSON."""

SLIDE_SCHEMA = {
    "type": "object",
    "properties": {
        "titel": {"type": "string"},
        "untertitel": {"type": "string"},
        "folien": {"type": "array", "items": {"type": "object", "properties": {
            "titel": {"type": "string"},
            "abschnitt": {"type": "boolean", "description": "true = Zwischentitel-Folie für einen neuen Teil (dann punkte leer)"},
            "punkte": {"type": "array", "items": {"type": "string"}},
            "notizen": {"type": "string"}},
            "required": ["titel", "abschnitt", "punkte", "notizen"], "additionalProperties": False}},
    },
    "required": ["titel", "untertitel", "folien"],
    "additionalProperties": False,
}

TALK_SYSTEM = """Du bereitest einen Berufsschüler auf einen Vortrag mit einer vorhandenen Präsentation vor.
Arbeite nur mit dem Inhalt der Folien (und ggf. vorhandener Sprechernotizen); ergänze Erklärungen, wo eine Folie ohne Hintergrundwissen schwer vorzutragen wäre.
Schreibe so, wie man frei spricht: kurz, klar, in eigenen Worten. Sprache: wie die Präsentation. Keine Markdown-Zeichen. Antworte ausschließlich mit dem verlangten JSON."""

TALK_SCHEMA = {
    "type": "object",
    "properties": {
        "titel": {"type": "string"},
        "dauer_minuten": {"type": "number", "description": "realistische Gesamtdauer"},
        "einstieg": {"type": "string", "description": "1–3 Sätze, mit denen man anfängt"},
        "folien": {"type": "array", "items": {"type": "object", "properties": {
            "nr": {"type": "integer"}, "titel": {"type": "string"},
            "stichpunkte": {"type": "array", "items": {"type": "string"}},
            "sprechtext": {"type": "string"}, "sekunden": {"type": "integer"}},
            "required": ["nr", "titel", "stichpunkte", "sprechtext", "sekunden"], "additionalProperties": False}},
        "schluss": {"type": "string"},
        "rueckfragen": {"type": "array", "items": {"type": "object", "properties": {
            "frage": {"type": "string"}, "antwort": {"type": "string"}},
            "required": ["frage", "antwort"], "additionalProperties": False},
            "description": "5–8 wahrscheinliche Rückfragen von Lehrkraft/Klasse mit kurzer Antwort"},
        "tipps": {"type": "array", "items": {"type": "string"}, "description": "3–5 konkrete Tipps für genau diesen Vortrag"},
    },
    "required": ["titel", "dauer_minuten", "einstieg", "folien", "schluss", "rueckfragen", "tipps"],
    "additionalProperties": False,
}

SLIDE_TYPES = {".pptx", ".odp", ".ppt", ".pdf"}


def _usage_kosten(usage: dict) -> str:
    k = usage.get("kosten")
    return "Abo" if usage.get("backend") == "abo" else (f"{k:.2f} $" if k is not None else "?")


def _target_number(d: Path) -> int:
    loc = L.location(d / "x") if L.root() in d.resolve().parents else L.Loc()
    if loc.fach and loc.topic:
        return next_number(d, loc.fach / C.ORIGINALE / loc.topic)
    return next_number(d)


def _store(tmp: Path, d: Path, title: str, suffix: str, note: str, kosten: str, art: str) -> Path:
    dst = L.unique(d / numbered(_target_number(d), title, suffix))
    d.mkdir(parents=True, exist_ok=True)
    shutil.move(str(tmp), dst)
    L.State().set(L.rel(dst), "einsortiert", note, art=art, generiert=True, kosten=kosten)
    return dst


# ---------------------------------------------------------------- Präsentation erstellen

def _rgb(hexstr: str):
    from pptx.dml.color import RGBColor
    return RGBColor.from_string(hexstr.lstrip("#").upper())


def build_pptx(p: dict, dst: Path, akzent: str = "#B4532A"):
    """Schlichtes 16:9-Design: dunkle Titel-/Abschnittsfolien, helle Inhaltsfolien mit Akzentlinie, Notizen je Folie."""
    from pptx import Presentation
    from pptx.util import Emu, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    W, H = prs.slide_width, prs.slide_height
    blank = prs.slide_layouts[6]
    dark, light, text, muted = _rgb("#1C1F26"), _rgb("#FFFFFF"), _rgb("#1D1D1F"), _rgb("#6B6B70")
    acc = _rgb(akzent)

    def bg(slide, color):
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = color

    def box(slide, x, y, w, h, txt, size, color, bold=False):
        tb = slide.shapes.add_textbox(x, y, w, h)
        tf = tb.text_frame
        tf.word_wrap = True
        tf.text = txt
        for par in tf.paragraphs:
            for r in par.runs:
                r.font.size, r.font.bold, r.font.color.rgb = Pt(size), bold, color
        return tf

    def bar(slide, x, y, w, h):
        from pptx.enum.shapes import MSO_SHAPE
        s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, w, h)
        s.fill.solid()
        s.fill.fore_color.rgb = acc
        s.line.fill.background()

    def notes(slide, txt):
        if txt:
            slide.notes_slide.notes_text_frame.text = txt

    m = Emu(640000)
    s = prs.slides.add_slide(blank)
    bg(s, dark)
    bar(s, m, Emu(2700000), Emu(900000), Emu(60000))
    box(s, m, Emu(2850000), W - 2 * m, Emu(1300000), p["titel"], 40, light, bold=True)
    if p.get("untertitel"):
        box(s, m, Emu(4200000), W - 2 * m, Emu(800000), p["untertitel"], 20, _rgb("#C9CCD3"))
    notes(s, p.get("notizen", ""))
    for i, f in enumerate(p["folien"], 2):
        s = prs.slides.add_slide(blank)
        if f.get("abschnitt") or not f.get("punkte"):
            bg(s, dark)
            bar(s, m, Emu(3000000), Emu(700000), Emu(50000))
            box(s, m, Emu(3150000), W - 2 * m, Emu(1200000), f["titel"], 34, light, bold=True)
        else:
            bg(s, light)
            bar(s, 0, 0, Emu(120000), H)
            box(s, m, Emu(420000), W - 2 * m, Emu(900000), f["titel"], 30, acc, bold=True)
            tf = box(s, m, Emu(1500000), W - 2 * m, H - Emu(2100000), "", 20, text)
            for k, pt in enumerate(f["punkte"]):
                par = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
                par.text = "•  " + pt
                par.space_after = Pt(10)
                for r in par.runs:
                    r.font.size, r.font.color.rgb = Pt(22 if len(f["punkte"]) <= 4 else 19), text
        box(s, W - Emu(1500000), H - Emu(500000), Emu(1100000), Emu(350000), str(i), 11, muted)
        notes(s, f.get("notizen", ""))
    prs.save(str(dst))


def erstellen(t: Path, log: Callable[[str], None] = print, thema: str = "", folien: int = 8, dauer: int = 10,
              hinweise: str = "", **_) -> Path:
    """Präsentation zu einem Thema (Ordner) erstellen; Vorgaben: Thema/Titel, Folienzahl, Dauer, freie Hinweise."""
    from .summary import kind_of
    if kind_of(t) != "thema":
        raise FillError("Eine Präsentation entsteht immer in einem Thema")
    folien = max(3, min(int(folien or 8), 30))
    dauer = max(2, min(int(dauer or 10), 90))
    state = L.State()
    files = topic_material(t, state, log)
    titel = (thema or "").strip() or display(t.name)
    fach = t.parent.name
    from . import faecher
    akzent = (faecher.get(fach) or {}).get("farbe") or "#B4532A"
    log(f"{len(files)} Datei(en) als Material, {folien} Folien für ca. {dauer} Minuten …")
    prompt = (f"Fach: {faecher.label(fach)}\nUnterrichtsthema: {display(t.name)}\n"
              f"Erstelle eine Präsentation zum Thema „{titel}“ mit genau {folien} Folien nach der Titelfolie "
              f"(inklusive Abschluss-/Fazitfolie) für einen Vortrag von etwa {dauer} Minuten.\n"
              + (f"Zusätzliche Vorgaben: {hinweise.strip()[:1500]}\n" if hinweise.strip() else "")
              + ("Material: die Unterrichtsdateien unten." if files else
                 "Zu diesem Thema gibt es noch kein lesbares Material – nutze gesichertes Fachwissen."))
    usage: dict = {}
    p = ask_json(prompt, SLIDE_SCHEMA, log=log, effort=C.EFFORT, files=files or None, system=SLIDE_SYSTEM, usage=usage)
    if not p.get("folien"):
        raise FillError("Claude hat keine Folien geliefert")
    tmpdir = Path(tempfile.mkdtemp(prefix="akari-pr-"))
    try:
        tmp = tmpdir / "p.pptx"
        build_pptx(p, tmp, akzent)
        note = f"Präsentation von Claude ({time.strftime('%d.%m.%Y %H:%M')}, {len(p['folien']) + 1} Folien)"
        dst = _store(tmp, t, f"Präsentation {p['titel'] or titel}", ".pptx", note, _usage_kosten(usage), "material")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    log(f"Fertig: {L.rel(dst)}")
    return dst


# ---------------------------------------------------------------- Vortrag vorbereiten

def slide_texts(p: Path) -> list[dict]:
    """Text (und vorhandene Notizen) je Folie bzw. Seite."""
    out = []
    if p.suffix.lower() == ".pptx":
        from pptx import Presentation
        prs = Presentation(str(p))
        for i, s in enumerate(prs.slides, 1):
            txt = " ".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip())
            nt = s.notes_slide.notes_text_frame.text if s.has_notes_slide and s.notes_slide.notes_text_frame else ""
            out.append({"nr": i, "text": " ".join(txt.split()), "notizen": " ".join(nt.split())})
        return out
    from . import viewer
    with pymupdf.open(viewer.as_pdf(p)) as d:
        for i, pg in enumerate(d, 1):
            out.append({"nr": i, "text": " ".join(pg.get_text().split()), "notizen": ""})
    return out


TALK_CSS = """
.f { margin-top: 9pt; }
.fh { font-weight: bold; color: #7a3b1d; font-size: 11pt; }
.t { color: #6b6b70; font-size: 8.5pt; }
.say { margin: 3pt 0 0 12pt; font-style: italic; }
"""


def talk_html(v: dict, quelle: str) -> str:
    e = html.escape
    total = sum(f["sekunden"] for f in v["folien"])
    parts = [f"<h1>Vortrag: {e(v['titel'])}</h1>",
             f"<div class='sub'>{e(quelle)} · ca. {round(v['dauer_minuten'])} Min. (Folien zusammen {total // 60}:{total % 60:02d}) · "
             f"erstellt {time.strftime('%d.%m.%Y')} mit Claude</div>",
             f"<h2>Einstieg</h2><div class='box'>{e(v['einstieg'])}</div>", "<h2>Folie für Folie</h2>"]
    for f in v["folien"]:
        parts.append(f"<div class='f'><span class='fh'>Folie {f['nr']}: {e(f['titel'])}</span> "
                     f"<span class='t'>· ca. {f['sekunden']} s</span><ul>"
                     + "".join(f"<li>{e(s)}</li>" for s in f["stichpunkte"]) + "</ul>"
                     f"<div class='say'>{e(f['sprechtext'])}</div></div>")
    parts.append(f"<h2>Schluss</h2><div class='box'>{e(v['schluss'])}</div>")
    if v["rueckfragen"]:
        parts.append("<h2>Mögliche Rückfragen</h2>" + "".join(
            f"<div class='q'>{i}. {e(q['frage'])}</div><div class='a'>{e(q['antwort'])}</div>"
            for i, q in enumerate(v["rueckfragen"], 1)))
    if v["tipps"]:
        parts.append("<h2>Tipps</h2><ul>" + "".join(f"<li>{e(t)}</li>" for t in v["tipps"]) + "</ul>")
    return "<body>" + "".join(parts) + "</body>"


def vortrag(p: Path, log: Callable[[str], None] = print, **_) -> Path:
    if not p.is_file() or p.suffix.lower() not in SLIDE_TYPES:
        raise FillError("Vortrag vorbereiten geht für Präsentationen (PPTX, ODP, PPT) und PDFs")
    slides = slide_texts(p)
    if not any(len(s["text"]) > 3 for s in slides):
        raise FillError("Auf den Folien ist kein lesbarer Text (z. B. nur Bilder)")
    material, total = [], 0
    for s in slides:
        line = f"Folie {s['nr']}: {s['text'][:1500]}" + (f"\n  Vorhandene Notizen: {s['notizen'][:1500]}" if s["notizen"] else "")
        if total + len(line) > TOTAL:
            log("Sehr lange Präsentation – hintere Folien werden nur gekürzt mitgeschickt")
            line = line[:200]
        material.append(line)
        total += len(line)
    name = display(L.base_stem(p))
    log(f"{len(slides)} Folie(n) gehen an Claude …")
    usage: dict = {}
    v = ask_json(f"Präsentation „{name}“ mit {len(slides)} Folien. Bereite den Vortrag vor: Einstieg, für JEDE Folie "
                 "(gleiche Nummern) Stichpunkte zum Ablesen, einen kurzen Sprechtext und die Zeit, dann Schluss, "
                 "wahrscheinliche Rückfragen und Tipps.\n\nFolien:\n" + "\n".join(material),
                 TALK_SCHEMA, log=log, effort=C.EFFORT, system=TALK_SYSTEM, usage=usage)
    tmpdir = Path(tempfile.mkdtemp(prefix="akari-vt-"))
    try:
        tmp = tmpdir / "v.pdf"
        html_to_pdf(talk_html(v, name), tmp, TALK_CSS)
        note = f"Vortragsvorbereitung von Claude zu „{name}“ ({time.strftime('%d.%m.%Y %H:%M')})"
        dst = _store(tmp, p.parent, f"Vortrag {name}", ".pdf", note, _usage_kosten(usage), "skript")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    log(f"Fertig: {L.rel(dst)}")
    return dst
