"""Zusammenfassungen mit Claude – pro Thema und pro Fach, als Lern-PDF in der Ablage.

Thema:  <Fach>/<NN_Thema>/NN_Zusammenfassung.pdf          (aus allen Dateien des Themas; ausgefüllte Versionen bevorzugt)
Fach:   <Fach>/00_Zusammenfassung/01_Zusammenfassung_<Fach>.pdf   (aus den Themen-Zusammenfassungen, sonst den Dateien)
Die Dateien sind Skripte; im Status steht `zusammenfassung: true`, damit sie nicht wieder als Material einfließen.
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

FACH_TOPIC = "00_Zusammenfassung"
PER_FILE = 25_000   # Zeichen je Datei
TOTAL = 150_000     # Zeichen insgesamt (≈ 40 000 Tokens)

SYSTEM = """Du schreibst Lernzusammenfassungen für einen Berufsschüler (Fachinformatiker Systemintegration, Vorbereitung auf Klassenarbeiten und die IHK-Prüfung).
Grundlage sind ausschließlich die mitgelieferten Unterrichtsmaterialien (Arbeitsblätter mit Lösungen, Skripte). Erfinde keine Inhalte, die dort nicht vorkommen; ergänze höchstens kurz, wo etwas ohne Erklärung unverständlich wäre.
Schreibe auf Deutsch (bei Englisch-Unterricht auf Englisch), knapp, fachlich korrekt, in eigenen Worten. Stichpunkte statt Fließtext, wichtige Zahlen, Befehle, Formeln und Abkürzungen exakt übernehmen.
Antworte ausschließlich mit dem verlangten JSON. Keine Markdown-Formatierung in den Texten."""

SCHEMA = {
    "type": "object",
    "properties": {
        "titel": {"type": "string"},
        "ueberblick": {"type": "string", "description": "2–4 Sätze: worum geht es, wozu braucht man es"},
        "abschnitte": {"type": "array", "items": {"type": "object", "properties": {
            "ueberschrift": {"type": "string"},
            "punkte": {"type": "array", "items": {"type": "string"}}},
            "required": ["ueberschrift", "punkte"], "additionalProperties": False}},
        "begriffe": {"type": "array", "items": {"type": "object", "properties": {
            "begriff": {"type": "string"}, "erklaerung": {"type": "string"}},
            "required": ["begriff", "erklaerung"], "additionalProperties": False}},
        "merke": {"type": "array", "items": {"type": "string"}, "description": "die wichtigsten Merksätze / typische Prüfungsfallen"},
        "fragen": {"type": "array", "items": {"type": "object", "properties": {
            "frage": {"type": "string"}, "antwort": {"type": "string"}},
            "required": ["frage", "antwort"], "additionalProperties": False},
            "description": "5–10 Übungsfragen mit kurzer Musterantwort"},
    },
    "required": ["titel", "ueberblick", "abschnitte", "begriffe", "merke", "fragen"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------- Material sammeln

def full_text(p: Path, chars: int = PER_FILE) -> str:
    """Ganzer Text einer Datei (PDF, Office über LibreOffice, Textdateien); leer, wenn nichts lesbar."""
    suf = p.suffix.lower()
    try:
        if suf == ".pdf":
            with pymupdf.open(p) as d:
                return " ".join(" ".join(pg.get_text() for pg in d).split())[:chars]
        if suf in C.CONVERTIBLE:
            pdf = L.convert_to_pdf(p)
            try:
                return full_text(pdf, chars)
            finally:
                shutil.rmtree(pdf.parent, ignore_errors=True)
        if suf in {".txt", ".md", ".csv", ".yml", ".yaml", ".py", ".sh", ".html", ".json", ".conf"}:
            return " ".join(p.read_text(encoding="utf-8", errors="replace").split())[:chars]
    except Exception:
        return ""
    return ""


def is_summary(rel: str | None, state: L.State) -> bool:
    """Von Akari erzeugt (Zusammenfassung, Präsentation, Vortrag) – fließt nicht wieder als Material ein."""
    st = (state.get(rel) or {}) if rel else {}
    return bool(st.get("zusammenfassung") or st.get("generiert"))


def topic_material(t: Path, state: L.State, log: Callable[[str], None]) -> dict[str, str]:
    fach = t.parent
    entry = L.topic_entry(t, fach, state, set())
    out, total = {}, 0
    for d in entry["dateien"]:
        rel = d["filled"] or d["rel"]
        if is_summary(rel, state) or d["typ"] == "ordner":
            continue
        txt = full_text(L.root() / rel, min(PER_FILE, TOTAL - total))
        if len(txt) < 40:
            log(f"übersprungen (kein lesbarer Text): {d['name']}")
            continue
        label = f"{d['name']} ({'Arbeitsblatt mit Lösungen' if d['filled'] else d['art'].capitalize()})"
        out[label] = txt
        total += len(txt)
        if total >= TOTAL:
            log("Materialgrenze erreicht – weitere Dateien werden nicht mitgeschickt")
            break
    return out


def summary_file(t: Path, state: L.State) -> Path | None:
    for f in sorted(t.iterdir()) if t.is_dir() else []:
        if f.is_file() and (state.get(L.rel(f)) or {}).get("zusammenfassung"):
            return f
    return None


# ---------------------------------------------------------------- PDF

CSS = """
@font-face { font-family: dv; src: url(DejaVuSans.ttf); }
@font-face { font-family: dv; src: url(DejaVuSans-Bold.ttf); font-weight: bold; }
* { font-family: dv, sans-serif; }
body { font-size: 10pt; line-height: 1.35; color: #1d1d1f; }
h1 { font-size: 18pt; margin: 0 0 2pt 0; color: #b4532a; }
.sub { font-size: 8.5pt; color: #6b6b70; margin-bottom: 10pt; }
.box { background-color: #fbf3e6; padding: 6pt 8pt; margin-bottom: 10pt; }
h2 { font-size: 12.5pt; margin: 12pt 0 4pt 0; color: #7a3b1d; }
ul { margin: 0 0 4pt 14pt; padding: 0; }
li { margin-bottom: 2pt; }
dt { font-weight: bold; margin-top: 4pt; }
dd { margin: 0 0 2pt 12pt; }
.q { font-weight: bold; margin-top: 6pt; }
.a { margin: 1pt 0 0 12pt; color: #2a4fa8; }
"""


def to_html(z: dict, quelle: str) -> str:
    e = html.escape
    parts = [f"<h1>{e(z['titel'])}</h1>", f"<div class='sub'>{e(quelle)} · erstellt {time.strftime('%d.%m.%Y')} mit Claude</div>",
             f"<div class='box'>{e(z['ueberblick'])}</div>"]
    for a in z["abschnitte"]:
        parts.append(f"<h2>{e(a['ueberschrift'])}</h2><ul>" + "".join(f"<li>{e(p)}</li>" for p in a["punkte"]) + "</ul>")
    if z["begriffe"]:
        parts.append("<h2>Fachbegriffe</h2><dl>" + "".join(
            f"<dt>{e(b['begriff'])}</dt><dd>{e(b['erklaerung'])}</dd>" for b in z["begriffe"]) + "</dl>")
    if z["merke"]:
        parts.append("<h2>Merke</h2><div class='box'><ul>" + "".join(f"<li>{e(m)}</li>" for m in z["merke"]) + "</ul></div>")
    if z["fragen"]:
        parts.append("<h2>Übungsfragen</h2>" + "".join(
            f"<div class='q'>{i}. {e(f['frage'])}</div><div class='a'>{e(f['antwort'])}</div>" for i, f in enumerate(z["fragen"], 1)))
    return "<body>" + "".join(parts) + "</body>"


def write_pdf(z: dict, quelle: str, dst: Path):
    html_to_pdf(to_html(z, quelle), dst)


def html_to_pdf(body: str, dst: Path, css: str = ""):
    """HTML (mit den Klassen aus CSS) als A4-PDF mit Seitenzahlen schreiben."""
    fonts = Path(C.FONT_REG).parent if C.FONT_REG else None
    story = pymupdf.Story(html=body, user_css=CSS + css, archive=pymupdf.Archive(str(fonts)) if fonts else None)
    page = pymupdf.paper_rect("a4")
    where = page + (50, 50, -50, -55)
    writer = pymupdf.DocumentWriter(str(dst))
    more = True
    while more:
        dev = writer.begin_page(page)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    with pymupdf.open(dst) as d:  # Seitenzahlen
        for i, pg in enumerate(d, 1):
            pg.insert_text((page.width - 95, page.height - 28), f"Seite {i} / {len(d)}", fontsize=8, color=(0.45, 0.45, 0.47))
        d.saveIncr()


# ---------------------------------------------------------------- Ablauf

def _store(tmp: Path, target_dir: Path, title: str, existing: Path | None, note: str, kosten: str) -> Path:
    if existing:
        bak = L.state_dir() / "backup" / time.strftime("%Y%m%d-%H%M%S") / L.rel(existing)
        bak.parent.mkdir(parents=True, exist_ok=True)
        dst = existing
        L.State().pop(L.rel(existing))
        shutil.move(str(existing), bak)
    else:
        fach = target_dir.parent
        n = next_number(target_dir, fach / C.ORIGINALE / target_dir.name)
        dst = target_dir / numbered(n, title, ".pdf")
    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(tmp), dst)
    L.State().set(L.rel(dst), "einsortiert", note, art="skript", zusammenfassung=True, kosten=kosten)
    return dst


def _ask(prompt: str, files: dict[str, str], log) -> tuple[dict, str]:
    usage: dict = {}
    z = ask_json(prompt, SCHEMA, log=log, effort=C.EFFORT, files=files, system=SYSTEM, usage=usage)
    k = usage.get("kosten")
    return z, "Abo" if usage.get("backend") == "abo" else (f"{k:.2f} $" if k is not None else "?")


def kind_of(p: Path) -> str | None:
    """'fach', 'thema' oder None (alles andere: Dateien, Originale, Eingang, ausgenommene Ordner …)."""
    if not p.is_dir():
        return None
    parts = p.resolve().relative_to(L.root()).parts
    if not parts or parts[0] not in {f.name for f in L.faecher()}:
        return None
    if len(parts) == 1:
        return "fach"
    if len(parts) == 2 and parts[1] != C.ORIGINALE and not parts[1].startswith(".") and parts[1] != FACH_TOPIC:
        return "thema"
    return None


def summarize(target: Path, log: Callable[[str], None] = print) -> Path:
    """Zusammenfassung für ein Thema oder ein ganzes Fach erstellen; gibt die PDF-Datei zurück."""
    kind = kind_of(target)
    if kind is None:
        raise FillError("Zusammenfassen geht nur für ein Fach oder ein Thema")
    return summarize_fach(target, log) if kind == "fach" else summarize_topic(target, log)


def summarize_topic(t: Path, log) -> Path:
    state = L.State()
    files = topic_material(t, state, log)
    if not files:
        raise FillError("Keine lesbaren Inhalte in diesem Thema (z. B. nur Scans oder Programme)")
    thema, fach = display(t.name), display(t.parent.name)
    log(f"{len(files)} Datei(en) gehen an Claude …")
    z, kosten = _ask(f"Fach: {fach}\nThema: {thema}\n\nErstelle eine Lernzusammenfassung zu diesem Thema "
                     f"aus den {len(files)} Unterrichtsmaterialien unten. Titel: „Zusammenfassung {thema}“.", files, log)
    return _finish(z, f"{fach} · {thema} · aus {len(files)} Datei(en)", t, "Zusammenfassung", summary_file(t, state), kosten, log)


def summarize_fach(fach: Path, log) -> Path:
    state = L.State()
    files, total = {}, 0
    for t in L.topics(fach):
        if t.name == FACH_TOPIC:
            continue
        sf = summary_file(t, state)
        if sf:   # vorhandene Themen-Zusammenfassung ist kompakter als die Rohdateien
            txt = full_text(sf, PER_FILE)
            label = f"Thema {display(t.name)} (Zusammenfassung)"
        else:
            parts = topic_material(t, state, log)
            txt = "\n".join(f"[{k}] {v[:6000]}" for k, v in parts.items())[:PER_FILE]
            label = f"Thema {display(t.name)}"
        if len(txt) >= 40 and total < TOTAL:
            files[label] = txt[:TOTAL - total]
            total += len(files[label])
    if not files:
        raise FillError("Keine lesbaren Inhalte in diesem Fach")
    name = display(fach.name)
    log(f"{len(files)} Thema/Themen gehen an Claude …")
    z, kosten = _ask(f"Fach: {name}\n\nErstelle eine Gesamt-Lernzusammenfassung über das ganze Fach aus den Materialien "
                     f"der {len(files)} Themen unten – ein Abschnitt pro Thema, in der Reihenfolge der Themen, "
                     f"plus fachübergreifende Begriffe, Merksätze und Übungsfragen. Titel: „Zusammenfassung {name}“.", files, log)
    tdir = fach / FACH_TOPIC
    return _finish(z, f"{name} · {len(files)} Themen", tdir, f"Zusammenfassung {name}",
                   summary_file(tdir, state), kosten, log)


def _finish(z: dict, quelle: str, tdir: Path, title: str, existing: Path | None, kosten: str, log) -> Path:
    tmpdir = Path(tempfile.mkdtemp(prefix="akari-zf-"))
    try:
        tmp = tmpdir / "z.pdf"
        write_pdf(z, quelle, tmp)
        note = f"Zusammenfassung von Claude ({time.strftime('%d.%m.%Y %H:%M')})"
        dst = _store(tmp, tdir, title, existing, note, kosten)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    log(f"Fertig: {L.rel(dst)}" + (" (über das Abo)" if kosten == "Abo" else f" (≈ {kosten})"))
    return dst
