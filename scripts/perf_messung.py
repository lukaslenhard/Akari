"""Performance-Messung: startet Akari mit einer realistischen Test-Ablage und misst Antwortzeiten.

Aufruf:
    python scripts/perf_messung.py --dir /pfad/zum/arbeitsordner [--runs 5] [--out messung.json] [--kein-browser]

Im Arbeitsordner entsteht beim ersten Lauf eine Ablage mit ~150 Dateien (8 Fächer, Originale/ausgefüllte Paare,
ein 40-seitiges Skript, drei ~10-MB-Scans, Bilder, Office-Dateien, Einträge im Drop-Fenster). Claude wird wie in den
Tests blockiert; Konten und Daten bleiben im Arbeitsordner.

„kalt“ = frisch gestarteter Server, leerer Seitenbild-Cache, erster Aufruf (Median über --runs Neustarts).
„warm“ = gleicher Aufruf direkt danach wiederholt (Median über --runs Wiederholungen).
Browser: headless Chromium (System-Chromium), Zeit vom Klick auf die Datei bis das erste Seitenbild geladen ist.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import socket
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import pymupdf  # noqa: E402

from akari import config as C  # noqa: E402

NAME, PW = "perf", "perf-messung-1"
SCHWELLE_MS = 300
SCHWELLE_BROWSER_MS = 1000

FAECHER = {
    "LF9": ["Einstieg OSI Modell", "Strukturierte Verkabelung", "WLAN", "VLAN", "IPv4 und Subnetting", "Docker Schulung",
            "IPv6 und Subnetting"],
    "LF8": ["Datenbankmodelle", "Datenbanktheorie", "SQL", "Java Wiederholung"],
    "LF7": ["Cyber physische Systeme", "Sensorik"],
    "LF6": ["Service Desk Workshop", "Wiederholung LF1"],
    "PuG": ["Künstliche Intelligenz", "Staat und Grundrechte", "Politische Entscheidungsprozesse", "Wiederholung PuG 10"],
    "Deutsch": ["Arbeitsprozesse beschreiben und Qualitätsmanagement", "Projektmanagement"],
    "Ethik": ["Verschwörungstheorien", "RAF", "KI und Verantwortung"],
    "Englisch": ["Job Applications", "Presentations"],
}
LANG = "LF9/05_IPv4_und_Subnetting/05_Skript_Subnetting_40_Seiten.pdf"
KLEIN = "LF9/01_Einstieg_OSI_Modell/01_Arbeitsblatt_OSI.pdf"
GROSS = "LF9/06_Docker_Schulung/03_Scan_Docker_Handout.pdf"


def _clean(s: str) -> str:
    return s.replace(" ", "_")


def blatt(path: Path, seiten: int = 2, titel: str = "Arbeitsblatt"):
    """Arbeitsblatt mit Text, Schreiblinien, Kästchen und Tabelle – wie echte Schulblätter."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    rnd = random.Random(str(path))
    for i in range(seiten):
        pg = doc.new_page()
        pg.insert_text((60, 60), f"{titel} – Seite {i + 1}", fontsize=14)
        y = 90
        for a in range(6):
            pg.insert_textbox(pymupdf.Rect(60, y, 535, y + 40),
                              f"Aufgabe {a + 1}: " + " ".join(rnd.choice(["Netzwerk", "Schicht", "Protokoll", "Adresse",
                                                                         "Router", "Switch", "Frame", "Paket"])
                                                              for _ in range(24)), fontsize=9)
            for k in range(3):
                pg.draw_line((60, y + 50 + k * 18), (535, y + 50 + k * 18))
            y += 110
        for r in range(4):
            for c in range(4):
                pg.draw_rect(pymupdf.Rect(60 + c * 118, 760 - r * 18 - 18, 178 + c * 118, 760 - r * 18))
    doc.save(path, deflate=True)


def scan(path: Path, mb: float = 10):
    """Eingescanntes Handout: Seiten mit Rauschbildern (nicht komprimierbar) – Gesamtgröße ≈ mb."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    seiten = 4
    w = 1240
    h = int(mb * 1024 * 1024 / seiten / (w * 3))
    rnd = random.Random(1)
    for _ in range(seiten):
        pg = doc.new_page()
        pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, rnd.randbytes(w * h * 3), False)
        pg.insert_image(pg.rect, pixmap=pix)
    doc.save(path)


def png(path: Path, w: int = 800, h: int = 600):
    path.parent.mkdir(parents=True, exist_ok=True)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    pix.set_rect(pix.irect, (200, 220, 240))
    pix.save(str(path))


def erzeugen(root: Path) -> int:
    """Test-Ablage anlegen (deterministisch)."""
    rnd = random.Random(42)
    for fach, themen in FAECHER.items():
        for ti, thema in enumerate(themen, 1):
            tdir = root / fach / f"{ti:02d}_{_clean(thema)}"
            odir = root / fach / C.ORIGINALE / tdir.name
            n = rnd.randint(4, 6)
            for i in range(1, n + 1):
                name = f"{i:02d}_{'Arbeitsblatt' if i % 2 else 'Skript'}_{_clean(thema)}_{i}"
                if i == 1 and rnd.random() < 0.6:  # ausgefülltes Blatt mit Original
                    blatt(odir / f"{name}.pdf", rnd.randint(1, 3), thema)
                    blatt(tdir / f"{name}{C.FILLED_MARK}.pdf", rnd.randint(2, 4), thema)
                elif i == 4:
                    tdir.mkdir(parents=True, exist_ok=True)
                    (tdir / f"{name}.docx").write_bytes(b"PK\x03\x04" + os.urandom(20000))
                elif i == 5:
                    png(tdir / f"{name}.png")
                else:
                    blatt(tdir / f"{name}.pdf", rnd.randint(1, 6), thema)
    blatt(root / LANG, 40, "Skript Subnetting")
    blatt(root / KLEIN, 1, "OSI")
    scan(root / GROSS)
    scan(root / "LF8/03_SQL/05_Scan_SQL_Tafelbild.pdf")
    scan(root / "Ethik/02_RAF/04_Scan_Zeitungsartikel.pdf")
    (root / "Riedenburg").mkdir(exist_ok=True)
    (root / "Riedenburg" / "praesi.odp").write_bytes(b"x")
    return sum(1 for p in root.rglob("*") if p.is_file())


def eingang_fuellen(root: Path):
    """Einträge im Drop-Fenster (mit Vorschlag) – wie nach einem Upload."""
    for i in range(6):
        d = root / C.STATE_DIRNAME / "neu" / f"perf{i:08d}"
        (d / "inhalt").mkdir(parents=True, exist_ok=True)
        blatt(d / "inhalt" / f"Upload_{i}.pdf", 2)
        meta = {"id": d.name, "name": f"Upload_{i}.pdf", "datei": f"Upload_{i}.pdf", "ordner": False,
                "status": "analysiert", "fehler": None, "erstellt": "08:00:00", "viewable": True, "fillable": True,
                "vorschlag": {"fach": "LF9", "thema": "04_VLAN", "thema_ist_neu": False, "art": "arbeitsblatt",
                              "titel": f"Upload {i}", "begruendung": "passt"}}
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """Akari in einem Thread (wie tests/test_browser.py), Claude blockiert."""

    def __init__(self):
        import uvicorn
        from akari import library as L
        from akari.web import create_app
        L.State.reset()
        self.port = _free_port()
        self.srv = uvicorn.Server(uvicorn.Config(create_app(watch=False), host="127.0.0.1", port=self.port,
                                                 log_level="warning"))
        self.t = threading.Thread(target=self.srv.run, daemon=True)

    def __enter__(self) -> str:
        self.t.start()
        while not self.srv.started:
            time.sleep(0.01)
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *a):
        self.srv.should_exit = True
        self.t.join(10)


def ms(fn) -> float:
    t = time.perf_counter()
    fn()
    return (time.perf_counter() - t) * 1000


def endpunkte(base: str, cookie: str) -> dict:
    c = httpx.Client(base_url=base, cookies={"akari_session": cookie}, timeout=60)

    def get(url):
        def f():
            r = c.get(url)
            r.raise_for_status()
            _ = r.content
        return f
    from urllib.parse import quote
    return {
        "GET /login": get("/login"),
        "GET /": get("/"),
        "GET /app.js": get("/app.js"),
        "GET /api/tree": get("/api/tree"),
        "GET /api/jobs": get("/api/jobs"),
        "GET /api/neu": get("/api/neu"),
        "GET /api/view (1 S.)": get(f"/api/view?rel={quote(KLEIN)}"),
        "GET /render S.1 (1 S.)": get(f"/render?rel={quote(KLEIN)}&p=0&w=900"),
        "GET /api/view (40 S.)": get(f"/api/view?rel={quote(LANG)}"),
        "GET /render S.1 (40 S.)": get(f"/render?rel={quote(LANG)}&p=0&w=900"),
        "GET /api/view (10-MB-Scan)": get(f"/api/view?rel={quote(GROSS)}"),
        "GET /render S.1 (10-MB-Scan)": get(f"/render?rel={quote(GROSS)}&p=0&w=900"),
        "GET /files (10-MB-Scan)": get("/files/" + quote(GROSS)),
    }


def browser(base: str, cookie: str, runs: int, cache: Path) -> dict:
    from playwright.sync_api import sync_playwright
    chromium = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome-stable")
    erster = ("() => { const i = document.querySelector('#pages img');"
              " return i && i.complete && i.naturalWidth > 0; }")
    out = {}
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=chromium)
        for label, rel, fach in (("Browser: 40-S.-PDF öffnen → S.1 sichtbar", LANG, "LF9"),
                                 ("Browser: 10-MB-Scan öffnen → S.1 sichtbar", GROSS, "LF9")):
            kalt, warm = [], []
            name = Path(rel).stem.split("_", 1)[1].replace("_", " ")
            for _ in range(runs):
                shutil.rmtree(cache, ignore_errors=True)
                ctx = b.new_context(viewport={"width": 1400, "height": 900})
                ctx.add_cookies([{"name": "akari_session", "value": cookie, "url": base}])
                pg = ctx.new_page()
                pg.goto(base + "/")
                pg.click(f"#nav button:has-text('{fach}')")
                row = pg.locator(f"#list .row:has-text('{name}')").first
                for ziel in (kalt, warm):  # 1. Öffnen: leerer Cache; 2. Öffnen: Browser-/Server-Cache warm
                    t = time.perf_counter()
                    row.click()
                    pg.wait_for_function(erster, polling="raf", timeout=30000)
                    ziel.append((time.perf_counter() - t) * 1000)
                    pg.click("#vClose")
                ctx.close()
            out[label] = {"kalt": statistics.median(kalt), "warm": statistics.median(warm)}
        b.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", required=True, help="Arbeitsordner (Ablage + Kontodaten)")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--out", help="Ergebnis als JSON")
    ap.add_argument("--kein-browser", action="store_true")
    a = ap.parse_args()

    work = Path(a.dir).resolve()
    root = work / "ablage"
    from akari import claude_fill, library as L, users

    def blocked(*_a, **_k):
        raise RuntimeError("Messung darf Claude nicht aufrufen")
    C.CLAUDE_BIN, C.BACKEND, C.DATA, C.PALETTE = "/nonexistent/claude", "", work / "data", work / "palette.json"
    claude_fill.anthropic.Anthropic = blocked

    if not root.exists():
        n = erzeugen(root)
        with L.use_root(root):
            L.set_ausgenommen(["Riedenburg"])
        print(f"Test-Ablage erzeugt: {n} Dateien in {root}")
    if not users.get(NAME):
        users.create(NAME, PW, admin=True, root=root)
    with Server():  # einmal öffnen: Bestand merken
        pass
    eingang_fuellen(root)
    cookie = users.make_session(users.get(NAME))
    cache = root / C.STATE_DIRNAME / "cache"
    print(f"Ablage: {sum(1 for p in root.rglob('*') if p.is_file() and C.STATE_DIRNAME not in p.parts)} Dateien")

    kalt: dict[str, list[float]] = {}
    warm: dict[str, list[float]] = {}
    for _ in range(a.runs):
        shutil.rmtree(cache, ignore_errors=True)
        with Server() as base:
            eps = endpunkte(base, cookie)
            for k, fn in eps.items():
                kalt.setdefault(k, []).append(ms(fn))
            for k, fn in eps.items():
                warm.setdefault(k, []).extend(ms(fn) for _ in range(a.runs))

    res = {k: {"kalt": statistics.median(kalt[k]), "warm": statistics.median(warm[k])} for k in kalt}
    if not a.kein_browser:
        with Server() as base:
            res |= browser(base, cookie, a.runs, cache)

    print("\n| Messpunkt | kalt (ms) | warm (ms) | Schwelle |\n|---|---:|---:|---|")
    for k, v in res.items():
        s = SCHWELLE_BROWSER_MS if k.startswith("Browser") else SCHWELLE_MS
        flag = "**über**" if max(v.values()) > s else "ok"
        print(f"| {k} | {v['kalt']:.0f} | {v['warm']:.0f} | {flag} |")
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
