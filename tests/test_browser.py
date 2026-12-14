"""Browser-Durchlauf der Hauptabläufe mit headless Chromium (Playwright, System-Chromium).

Startet die echte App in einem Thread; Claude wird wie in test_akari.py durch Fake-Clients ersetzt.
Wird übersprungen, wenn Playwright oder Chromium fehlen.
"""
import re
import shutil
import socket
import threading
import time

import pymupdf
import pytest

from test_akari import PLAN, REVIEW_OK, FakeClient, make_sheet, root, vs  # noqa: F401  (root ist eine Fixture)

playwright = pytest.importorskip("playwright.sync_api")
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome-stable")
pytestmark = pytest.mark.skipif(not CHROMIUM, reason="kein Chromium installiert")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_long_pdf(path, pages=5):
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((60, 80), f"Seite {i + 1}", fontsize=14)
    doc.save(path)


@pytest.fixture
def server(root, monkeypatch):  # noqa: F811
    import uvicorn
    from akari import inbox, pipeline
    from akari.claude_fill import Filler
    from akari.web import create_app

    monkeypatch.setattr(pipeline, "Filler", lambda log: Filler(log=log, client=FakeClient(PLAN, REVIEW_OK)))
    real = inbox.vorschlagen
    monkeypatch.setattr(inbox, "vorschlagen",
                        lambda p, log, **kw: real(p, log, **{**kw, "client": FakeClient(vs(titel="Upload"))}))
    make_long_pdf(root / "ITS" / "01_OSI" / "02_Viele_Seiten.pdf")

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(watch=False), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(5)


@pytest.fixture
def page(server):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM)
        pg = browser.new_page(viewport={"width": 1400, "height": 900})
        pg.set_default_timeout(8000)
        yield pg
        browser.close()


def _home(base):
    """Startseite – die App hängt die aktuelle Seite als #… an."""
    return re.compile(re.escape(base) + r"/(#.*)?$")


def _ablage(page):
    page.click("#tabs button[data-page=ablage]")


def _login(page, base, name, pw):
    page.goto(base + "/login")
    page.fill("input[name=name]", name)
    page.fill("input[name=passwort]", pw)
    page.click("#btn")
    page.wait_for_url(_home(base))


def test_hauptablaeufe(page, server, root, tmp_path):  # noqa: F811
    base = server
    # Ersteinrichtung
    page.goto(base + "/")
    page.wait_for_url(base + "/setup")
    page.fill("input[name=name]", "lukas")
    page.fill("input[name=passwort]", "akari-test-1")
    page.click("#btn")
    page.wait_for_url(_home(base))

    # Startseite ist Standard; Dateibaum unter „Ablage“
    page.wait_for_selector(".start h1:has-text('lukas')")
    _ablage(page)
    page.wait_for_selector("#nav button:has-text('ITS')")
    # Kachel-Ansicht ist Standard: Kachel mit Vorschaubild der ersten Seite
    tile = "#list .tile:has-text('Viele Seiten')"
    page.wait_for_selector(tile)
    img = page.locator(tile + " .pv img")
    img.wait_for()
    page.wait_for_function("i => i.complete && i.naturalWidth > 0", arg=img.element_handle())

    # Viewer: lange PDF öffnen und scrollen
    page.click(tile)
    page.wait_for_selector("#pages img")
    page.wait_for_function("document.querySelectorAll('#pages img').length === 5")
    m = page.evaluate("""() => { const p = document.getElementById('pages'), v = document.getElementById('view');
        p.scrollTop = 400; return {client: p.clientHeight, scroll: p.scrollHeight, top: p.scrollTop,
        view: v.offsetHeight, win: innerHeight}; }""")
    assert m["scroll"] > m["client"], m
    assert m["top"] > 0, m
    assert m["view"] <= m["win"], m
    page.click("#vClose")

    # Löschen über die Kachel, dann Rückgängig
    page.once("dialog", lambda d: d.accept())
    page.hover(tile)
    page.click(tile + " .del")
    page.wait_for_selector(tile, state="detached")
    assert not (root / "ITS" / "01_OSI" / "02_Viele_Seiten.pdf").exists()
    page.click("#toast button:has-text('Rückgängig')")
    page.wait_for_selector(tile)
    assert (root / "ITS" / "01_OSI" / "02_Viele_Seiten.pdf").exists()

    # Umschalten auf die Liste (wird gemerkt)
    page.click(".vtoggle button:has-text('Liste')")
    page.wait_for_selector("#list .row:has-text('Viele Seiten')")
    page.reload()
    page.wait_for_selector("#list .row:has-text('Viele Seiten')")

    # Upload mit automatischem Einsortieren
    src = tmp_path / "Upload Blatt.pdf"
    make_sheet(src)
    page.click("#addBtn")
    page.set_input_files("#files", str(src))
    page.wait_for_selector("#list .row:has-text('Upload')", timeout=15000)
    assert (root / "ITS" / "01_OSI" / "03_Upload.pdf").exists()
    page.click("#inbox [data-close]")

    # Konto anlegen
    page.click("#userBtn")
    page.click("#mUsers")
    page.fill("#nuName", "max")
    page.fill("#nuDisp", "Max")
    page.fill("#nuPw", "max-pw-123")
    page.click("#nuAdd")
    page.wait_for_selector("#userRows td:has-text('max')")
    assert page.inner_text("#nuMsg") == "Konto angelegt."
    page.click("#usersDlg [data-close]")

    # Passwort ändern, abmelden, mit neuem Passwort anmelden
    page.click("#userBtn")
    page.click("#mPw")
    page.fill("#pwOld", "akari-test-1")
    page.fill("#pwNew", "akari-test-2")
    page.click("#pwSave")
    page.wait_for_selector("#toast:has-text('Passwort geändert')")
    page.click("#userBtn")
    page.click("#userMenu form button")
    page.wait_for_url(base + "/login*")
    _login(page, base, "lukas", "akari-test-2")
    _ablage(page)
    page.wait_for_selector("#nav button:has-text('ITS')")

    # Zweites Konto sieht nichts von lukas
    page.click("#userBtn")
    page.click("#userMenu form button")
    page.wait_for_url(base + "/login*")
    _login(page, base, "max", "max-pw-123")
    _ablage(page)
    page.wait_for_selector("#list .empty")
    assert page.locator("#nav > button").count() == 0


def test_start_aufgaben_noten_faecher_praesentieren(page, server, root):  # noqa: F811
    base = server
    page.goto(base + "/")
    page.wait_for_url(base + "/setup")
    page.fill("input[name=name]", "lukas")
    page.fill("input[name=passwort]", "akari-test-1")
    page.click("#btn")
    page.wait_for_selector(".start .stats")
    assert page.locator("#tabs button.on").inner_text() == "Start"

    # Aufgabe über die Schnellerfassung, Häkchen setzt sie auf erledigt (mit Rückgängig)
    page.fill(".quick input[type=text]", "Referat VLAN vorbereiten")
    page.press(".quick input[type=text]", "Enter")
    page.wait_for_selector(".start .task:has-text('Referat VLAN')")
    page.click("#tabs button[data-page=aufgaben]")
    page.wait_for_selector(".tgroup:has-text('Ohne Datum') .task:has-text('Referat VLAN')")
    page.click(".task:has-text('Referat VLAN')")                       # bearbeiten: Datum heute
    page.fill("#tkDatum", time.strftime("%Y-%m-%d"))
    page.click("#tkSave")
    page.wait_for_selector(".tgroup.today .task:has-text('Referat VLAN')")
    assert page.inner_text("#tbAufgaben") == "1"
    page.check(".task:has-text('Referat VLAN') .tcheck")
    page.wait_for_selector("#toast button:has-text('Rückgängig')")
    page.wait_for_selector(".empty:has-text('Keine offenen Aufgaben')")
    assert page.inner_text("#tbAufgaben") == ""

    # Noten: Schulaufgabe (×2) und Ex (×1) → Schnitt 2,33
    page.click("#tabs button[data-page=noten]")
    page.wait_for_selector(".ncard:has-text('ITS')")
    for note, art in (("2", "schulaufgabe"), ("3", "ex")):
        page.click(".ncard:has-text('ITS') button:has-text('Note')")
        page.fill("#ntNote", note)
        page.select_option("#ntArt", art)
        page.click("#ntSave")
        page.wait_for_selector(f".ncard:has-text('ITS') .ntable td.nv:text-is('{note}')")
    page.wait_for_selector(".ncard:has-text('ITS') .nschnitt:text-is('2,33')")
    page.click(".ncard:has-text('ITS') button:has-text('Note')")
    page.fill("#ntNote", "9")
    page.click("#ntSave")
    page.wait_for_selector("#ntMsg:has-text('1 bis 6')")
    page.click("#noteDlg [data-close]")

    # Fächer: neues Fach mit vollem Namen erscheint in der Navigation
    page.click("#tabs button[data-page=ablage]")
    page.click("nav .navcfg")
    page.fill("#nfName", "LF9")
    page.fill("#nfTitel", "Netzwerke")
    page.click("#nfAdd")
    page.wait_for_function("() => [...document.querySelectorAll('#fachRows .fachrow input[type=text]')].some(i => i.value === 'LF9')")
    page.click("#faecherDlg [data-close]")
    page.wait_for_selector("#nav button:has-text('Netzwerke')")
    assert (root / "LF9").is_dir()

    # Präsentieren: Vollbild-Ansicht, Pfeiltasten blättern, Esc beendet
    page.click("#nav button:has-text('ITS')")
    page.click("#list .tile:has-text('Viele Seiten')")
    page.wait_for_selector("#pages img")
    page.click("#vPresent")
    page.wait_for_selector("#present.show #psImg")
    assert page.inner_text("#psNum") == "1 / 5"
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    assert page.inner_text("#psNum") == "3 / 5"
    page.wait_for_function("() => document.getElementById('psImg').complete && document.getElementById('psImg').naturalWidth > 0")
    page.keyboard.press("Escape")
    page.wait_for_selector("#present", state="hidden")
    assert page.is_visible("#view")                                    # Viewer bleibt offen

    # Präsentation erstellen: Dialog aus dem Themenkopf
    page.click(".topic:has-text('OSI') button:has-text('Präsentation')")
    assert page.input_value("#prThema") == "OSI"
    page.click("#praesiDlg [data-close]")

    # Startseite zeigt Notenschnitt und Fächer
    page.click("#tabs button[data-page=start]")
    page.wait_for_selector(".stat:has-text('Notenschnitt') b:text-is('2,33')")
    page.wait_for_selector(".fchip.big:has-text('Netzwerke')")
