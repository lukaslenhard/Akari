"""Regressionstests für Ablage, Umstellung, Neuordnen, Überwachung und Drop-Fenster."""
import io
import json
import os
import threading
import time
from pathlib import Path

import pytest

from akari import config as C
from akari import library as L
from tests.test_akari import make_sheet, root  # noqa: F401  (Fixture)


# ------------------------------------------------------------------ 1. Umstellung mit liegengebliebener Punktdatei

def test_umstellung_punktdatei_zweiter_lauf_ohne_wirkung(tmp_path, monkeypatch):
    from akari import migrate
    r = (tmp_path / "Alt").resolve()
    monkeypatch.setattr(C, "ROOT", r)
    make_sheet(r / "1. Lehrjahr/ITS/01_T/Arbeitsblätter/01_TCP_ausgefuellt.pdf")
    make_sheet(r / "1. Lehrjahr/ITS/Originale/01_T/01_TCP.pdf")
    (r / "1. Lehrjahr/ITS/01_T/.directory").write_text("[Desktop Entry]")
    (r / "Riedenburg").mkdir(); (r / "Riedenburg/p.odp").write_bytes(b"x")
    migrate.run(apply=True, log=lambda m: None)
    assert not migrate.needed() and not (r / "1. Lehrjahr").exists()
    assert (r / "ITS/01_T/01_TCP_ausgefuellt.pdf").exists()
    migrate.run(apply=True, log=lambda m: None)  # zweiter Lauf (z. B. Serverstart) ändert nichts
    assert L.ausgenommen() == {"Riedenburg"} and [f.name for f in L.faecher()] == ["ITS"]


def test_umstellung_nimmt_vorhandene_faecher_nicht_aus(tmp_path, monkeypatch):
    from akari import migrate
    r = (tmp_path / "Alt").resolve()
    monkeypatch.setattr(C, "ROOT", r)
    make_sheet(r / "1. Lehrjahr/ITS/01_T/01_A.pdf")
    make_sheet(r / "AP/01_Java/01_B.pdf")  # schon im neuen Schema
    (r / "Riedenburg").mkdir(); (r / "Riedenburg/p.odp").write_bytes(b"x")
    migrate.run(apply=True, log=lambda m: None)
    assert L.ausgenommen() == {"Riedenburg"}


# ------------------------------------------------------------------ 2./3. Neuordnen: Journal zuerst, Undo ohne Überschreiben

def test_ordnen_fehler_mittendrin_rollt_zurueck(root, monkeypatch):
    from akari import organize as O
    a, b = root / "ITS/a.txt", root / "ITS/b.txt"
    a.write_text("A"); b.write_text("B")
    pl = {"fach": "ITS", "themen": [], "moves": [["ITS/a.txt", "ITS/01_OSI/02_a.txt"], ["ITS/b.txt", "ITS/01_OSI/03_b.txt"]]}
    real, calls = O.shutil.move, []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) == 4:
            raise OSError("Platte voll")
        return real(src, dst)
    monkeypatch.setattr(O.shutil, "move", flaky)
    with pytest.raises(OSError):
        O.apply(pl, log=lambda m: None)
    assert a.read_text() == "A" and b.read_text() == "B"
    assert not (root / "ITS/01_OSI/02_a.txt").exists()
    assert not list(L.state_dir().glob("ordnen-*"))


def test_ordnen_fehler_in_kette_rollt_zurueck(root, monkeypatch):
    from akari import organize as O
    a, b = root / "ITS/a.txt", root / "ITS/b.txt"
    a.write_text("A"); b.write_text("B")
    real, calls = O.shutil.move, []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) == 4:
            raise OSError("Platte voll")
        return real(src, dst)
    monkeypatch.setattr(O.shutil, "move", flaky)
    with pytest.raises(OSError):
        O.apply({"fach": "ITS", "themen": [], "moves": [["ITS/a.txt", "ITS/b.txt"], ["ITS/b.txt", "ITS/c.txt"]]},
                log=lambda m: None)
    assert a.read_text() == "A" and b.read_text() == "B" and not (root / "ITS/c.txt").exists()
    assert not list((L.state_dir() / "journal").glob("*.json"))


def test_ordnen_journal_vor_dem_verschieben(root, monkeypatch):
    from akari import organize as O
    a = root / "ITS/a.txt"; a.write_text("A")
    pl = {"fach": "ITS", "themen": [], "moves": [["ITS/a.txt", "ITS/01_OSI/02_a.txt"]]}
    seen = []
    real = O.shutil.move
    monkeypatch.setattr(O.shutil, "move", lambda s, d: (seen.append(list((L.state_dir() / "journal").glob("*.json"))), real(s, d))[1])
    O.apply(pl, log=lambda m: None)
    assert seen[0], "Journal muss vor der ersten Verschiebung geschrieben sein"


def test_undo_kette_ueberschreibt_nichts(root):
    from akari import organize as O
    a, b = root / "ITS/a.txt", root / "ITS/b.txt"
    a.write_text("A"); b.write_text("B")
    j = O.apply({"fach": "ITS", "themen": [], "moves": [["ITS/a.txt", "ITS/b.txt"], ["ITS/b.txt", "ITS/c.txt"]]},
                log=lambda m: None)
    assert (root / "ITS/b.txt").read_text() == "A" and (root / "ITS/c.txt").read_text() == "B"
    O.undo(j, log=lambda m: None)
    assert a.read_text() == "A" and b.read_text() == "B" and not (root / "ITS/c.txt").exists()


def test_undo_ueberschreibt_keine_neue_datei(root):
    from akari import organize as O
    a = root / "ITS/a.txt"; a.write_text("A")
    j = O.apply({"fach": "ITS", "themen": [], "moves": [["ITS/a.txt", "ITS/01_OSI/02_a.txt"]]}, log=lambda m: None)
    a.write_text("neu")  # inzwischen eine neue Datei mit dem alten Namen
    O.undo(j, log=lambda m: None)
    assert a.read_text() == "neu" and (root / "ITS/a (2).txt").read_text() == "A"


# ------------------------------------------------------------------ 4./7. Überwachung

def test_watcher_symlink_nach_aussen(root, tmp_path):
    from akari import watch as W
    from akari.pipeline import Worker
    L.baseline(L.State())
    outside = tmp_path / "fremd.pdf"; make_sheet(outside)
    (root / "Eingang").mkdir(exist_ok=True)
    (root / "Eingang/link.pdf").symlink_to(outside)
    submitted = []
    w = Worker(); w.submit = lambda p, force=False: submitted.append(p)
    wt = W.Watcher(w, log=print, root=root)
    wt.scan(); wt.scan()
    assert submitted == []


def test_watcher_thread_ueberlebt_fehler(root, monkeypatch):
    from akari import watch as W
    from akari.pipeline import Worker
    wt = W.Watcher(Worker(), log=lambda m: None, root=root)
    calls = []

    def scan():
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("kaputt")
    wt.scan = scan
    wt.start()
    deadline = time.time() + 5
    while len(calls) < 2 and time.time() < deadline:
        wt.ev.set(); time.sleep(0.05)
    assert len(calls) >= 2 and wt.is_alive()


def test_watcher_leere_datei_kein_dauerscan(root):
    from akari import watch as W
    from akari.pipeline import Worker
    L.baseline(L.State())
    leer = root / "Eingang/leer.pdf"; leer.parent.mkdir(exist_ok=True); leer.write_bytes(b"")
    old = time.time() - 10; os.utime(leer, (old, old))
    submitted = []
    w = Worker(); w.submit = lambda p, force=False: submitted.append(p)
    wt = W.Watcher(w, log=print, root=root)
    wt.scan(); wt.scan(); wt.scan()
    assert submitted == [] and wt.seen == {}


# ------------------------------------------------------------------ 5./10. Drop-Fenster

@pytest.mark.parametrize("payload", [b"kein zip", b"PK\x03\x04kaputt"])
def test_inbox_kaputtes_zip_raeumt_auf(root, monkeypatch, payload):
    from akari import inbox
    monkeypatch.setattr(inbox, "_suggest", lambda *a, **k: None)
    with L.use_root(root):
        with pytest.raises(ValueError, match="ZIP"):
            inbox.add("x.zip", io.BytesIO(payload))
        assert not inbox._dir().exists() or not any(inbox._dir().iterdir())


def test_inbox_stream_fehler_raeumt_auf(root):
    from akari import inbox

    class Kaputt:
        def read(self, n):
            raise OSError("Verbindung abgebrochen")
    with L.use_root(root):
        with pytest.raises(OSError):
            inbox.add("x.pdf", Kaputt())
        assert not inbox._dir().exists() or not any(inbox._dir().iterdir())


def test_inbox_listing_verschwundener_eintrag(root, monkeypatch):
    from akari import inbox
    monkeypatch.setattr(inbox, "_suggest", lambda *a, **k: None)
    with L.use_root(root):
        inbox.add("ok.pdf", io.BytesIO(b"x"))
        (inbox._dir() / "weg").symlink_to(inbox._dir() / "gibtsnicht")  # stat() → FileNotFoundError
        assert [m["name"] for m in inbox.listing()] == ["ok.pdf"]


# ------------------------------------------------------------------ 6. LibreOffice-Umwandlung

FAKE_SOFFICE = r'''#!/usr/bin/env python3
import os, sys, json, pathlib, subprocess
a = sys.argv[1:]
with open(os.environ["SOFFICE_LOG"], "a") as f:
    f.write(json.dumps(a) + "\n")
if os.environ.get("SOFFICE_MODE") == "fail":
    sys.exit(1)
if os.environ.get("SOFFICE_MODE") == "hang":
    child = subprocess.Popen(["sleep", "60"])
    pathlib.Path(os.environ["SOFFICE_CHILD"]).write_text(str(child.pid))
    child.wait()
out = pathlib.Path(a[a.index("--outdir") + 1])
(out / (pathlib.Path(a[-1]).stem + ".pdf")).write_bytes(b"%PDF-1.4")
'''


@pytest.fixture
def soffice(tmp_path, monkeypatch):
    exe = tmp_path / "bin/soffice"; exe.parent.mkdir(); exe.write_text(FAKE_SOFFICE); exe.chmod(0o755)
    monkeypatch.setattr(L.shutil, "which", lambda n: str(exe))
    monkeypatch.setenv("SOFFICE_LOG", str(tmp_path / "soffice.log"))
    tmp = tmp_path / "tmp"; tmp.mkdir()
    monkeypatch.setattr(L.tempfile, "tempdir", str(tmp))
    src = tmp_path / "a.docx"; src.write_bytes(b"x")
    return src, tmp, tmp_path / "soffice.log"


def test_convert_eigenes_profil_und_aufraeumen(soffice):
    src, tmp, log = soffice
    pdf = L.convert_to_pdf(src)
    assert pdf.exists()
    args = json.loads(log.read_text().splitlines()[0])
    prof = [x for x in args if x.startswith("-env:UserInstallation=file://")]
    assert prof and not Path(prof[0].removeprefix("-env:UserInstallation=file://")).exists()
    assert list(tmp.iterdir()) == [pdf.parent]  # nur der Ausgabeordner bleibt (der Aufrufer räumt ihn weg)


def test_convert_fehler_hinterlaesst_nichts(soffice, monkeypatch):
    src, tmp, _ = soffice
    monkeypatch.setenv("SOFFICE_MODE", "fail")
    with pytest.raises(Exception):
        L.convert_to_pdf(src)
    assert list(tmp.iterdir()) == []


def test_convert_timeout_beendet_ganze_gruppe(soffice, monkeypatch, tmp_path):
    src, tmp, _ = soffice
    monkeypatch.setenv("SOFFICE_MODE", "hang")
    monkeypatch.setenv("SOFFICE_CHILD", str(tmp_path / "child"))
    monkeypatch.setattr(L, "SOFFICE_TIMEOUT", 1.5)
    with pytest.raises(Exception):
        L.convert_to_pdf(src)
    pid = int((tmp_path / "child").read_text())
    time.sleep(0.2)
    try:
        os.kill(pid, 0)
        alive = Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except ProcessLookupError:
        alive = False
    assert not alive and list(tmp.iterdir()) == []


# ------------------------------------------------------------------ 8. Nummernvergabe parallel

def test_ablegen_parallel_eindeutige_nummern(root, monkeypatch):
    from akari import organize as O
    real = L.move

    def slow(src, dest):
        time.sleep(0.3)
        return real(src, dest)
    monkeypatch.setattr(L, "move", slow)
    files = []
    for n in ("a", "b"):
        f = root / "Eingang" / f"{n}.pdf"; make_sheet(f); files.append(f)
    out = []

    def run(f):
        with L.use_root(root):
            out.append(O.ablegen(f, {"fach": "ITS", "thema": "VLAN", "art": "skript", "titel": f.stem}, log=lambda m: None))
    ts = [threading.Thread(target=run, args=(f,)) for f in files]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len({p.parent for p in out}) == 1
    assert sorted(p.name[:2] for p in out) == ["01", "02"]


# ------------------------------------------------------------------ 9. Kennzeichen „ausgefüllt“

def test_ausgefuellt_nur_genaues_kennzeichen():
    assert not L.is_filled(Path("03_Sportfest_ausgefallen.pdf"))
    assert L.base_stem(Path("03_Sportfest_ausgefallen.pdf")) == "03_Sportfest_ausgefallen"
    assert L.is_filled(Path("03_X_ausgefuellt.pdf")) and L.base_stem(Path("03_X_ausgefuellt.pdf")) == "03_X"
    assert L.is_filled(Path("03_X_ausgefuellt (2).pdf")) and L.base_stem(Path("03_X_ausgefuellt (2).pdf")) == "03_X"


def test_has_filled_sibling_nicht_bei_ausgefallen(root):
    p = root / "ITS/01_OSI/03_Sportfest.pdf"; make_sheet(p)
    make_sheet(root / "ITS/01_OSI/03_Sportfest_ausgefallen.pdf")
    assert not L.has_filled_sibling(p)


# ------------------------------------------------------------------ 11. ablage.json atomar

def test_set_ausgenommen_atomar(root, monkeypatch):
    from akari import jsonio
    f = L.state_dir() / "ablage.json"
    before = f.read_text(encoding="utf-8")

    def boom(*a):
        raise OSError("Absturz")
    with monkeypatch.context() as m:
        m.setattr(jsonio.os, "replace", boom)
        with pytest.raises(OSError):
            L.set_ausgenommen(["Riedenburg", "Neu"])
    assert f.read_text(encoding="utf-8") == before
    L.set_ausgenommen(["Riedenburg", "Neu"])
    assert L.ausgenommen() == {"Riedenburg", "Neu"}
