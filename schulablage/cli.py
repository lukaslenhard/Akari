"""Kommandozeile / lokaler Client."""
from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import config as C
from . import library as L


def _ensure_state() -> L.State:
    state = L.State()
    if not state.initialized:
        n = L.baseline(state)
        print(f"Erster Start: {n} vorhandene Datei(en) als Bestand gemerkt (werden nicht automatisch ausgefüllt).")
    return state


def cmd_status(a):
    state = L.State()
    total = {"ausgefuellt": 0}
    for lj in L.tree(state):
        print(f"\n{lj['name']}")
        for f in lj["faecher"]:
            counts: dict[str, int] = {}
            for d in f["docs"]:
                counts[d["status"]] = counts.get(d["status"], 0) + 1
                total[d["status"]] = total.get(d["status"], 0) + 1
            info = ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "leer"
            print(f"  {f['name']:<18} {info}")
            if a.verbose:
                for d in f["docs"]:
                    if d["status"] != "ausgefuellt":
                        print(f"      [{d['status']}] {d['original']}" + (f" – {d['note']}" if d.get("note") else ""))
    print("\nGesamt: " + ", ".join(f"{v} {k}" for k, v in sorted(total.items())))
    if not state.initialized:
        print("(Noch nicht eingerichtet – beim ersten 'app'/'serve'/'watch'/'scan' werden vorhandene Dateien als Bestand gemerkt.)")


def cmd_init(a):
    state = L.State()
    n = L.baseline(state)
    print(f"{n} Datei(en) als Bestand gemerkt. Ab jetzt werden nur neue Dateien automatisch ausgefüllt.")


def _run_sync(paths: list[Path], force: bool):
    from .pipeline import process
    ok = True
    for p in paths:
        print(f"\n▶ {L.rel(p)}")
        try:
            res = process(p, log=lambda m: print("  " + m, flush=True), force=force)
            print(f"  → {res}")
        except Exception as e:
            ok = False
            print(f"  FEHLER: {e}")
    return ok


def cmd_fill(a):
    _ensure_state()
    paths = []
    for s in a.paths:
        p = Path(s).expanduser().resolve()
        try:
            L.rel(p)
        except ValueError:
            sys.exit(f"{p} liegt nicht im Berufsschulordner {L.root()}")
        if not p.is_file():
            sys.exit(f"{p} existiert nicht")
        paths.append(p)
    sys.exit(0 if _run_sync(paths, a.force) else 1)


def cmd_scan(a):
    state = _ensure_state()
    from .pipeline import reset_stuck
    reset_stuck(state)
    if a.all:
        todo = [p for p in L.candidates() if (state.get(L.rel(p)) or {}).get("status") in (None, "bestand", "fehler")]
    else:
        todo = [p for p in L.candidates() if (state.get(L.rel(p)) or {}).get("status") in (None, "fehler")]
    if not todo:
        print("Nichts zu tun – keine neuen Arbeitsblätter.")
        return
    print(f"{len(todo)} Datei(en):")
    for p in todo:
        print("  " + L.rel(p))
    if a.dry:
        return
    sys.exit(0 if _run_sync(todo, False) else 1)


def cmd_watch(a):
    state = _ensure_state()
    from .pipeline import Worker, reset_stuck
    from .watch import Watcher
    reset_stuck(state)
    w = Worker(); w.start()
    Watcher(w).start()
    print("Lege neue Arbeitsblätter, Office-Dateien oder ZIPs in den Berufsschulordner – Strg+C beendet.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def _serve(host: str, port: int, watch: bool, open_browser: bool):
    import uvicorn
    from .web import create_app
    if host not in ("127.0.0.1", "localhost", "::1") and not C.TOKEN:
        sys.exit("Ohne SCHULABLAGE_TOKEN nur auf localhost erlaubt – sonst könnte jeder im Netz deine Dateien sehen.\n"
                 "Setze z. B.  export SCHULABLAGE_TOKEN=$(python -c 'import secrets;print(secrets.token_urlsafe(24))')")
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0', '::') else host}:{port}/"
    print(f"Schulablage läuft auf {url}  (Ablage: {L.root()})", flush=True)
    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(watch=watch), host=host, port=port, log_level="warning")


def cmd_app(a):
    _serve("127.0.0.1", a.port, watch=True, open_browser=not a.no_browser)


def cmd_serve(a):
    _serve(a.host, a.port, watch=a.watch, open_browser=False)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="schulablage", description="Berufsschuldateien verwalten und neue Arbeitsblätter mit Claude ausfüllen.")
    ap.add_argument("--root", help=f"Berufsschulordner (Standard: {C.ROOT}, oder SCHULABLAGE_ROOT)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("app", help="lokale App: Oberfläche im Browser + Ordner-Überwachung")
    p.add_argument("--port", type=int, default=8765); p.add_argument("--no-browser", action="store_true")
    p.set_defaults(fn=cmd_app)

    p = sub.add_parser("serve", help="Web-App für Server/Netzwerk (mit SCHULABLAGE_TOKEN)")
    p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=8765)
    p.add_argument("--watch", action="store_true", help="zusätzlich den Ordner überwachen")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("watch", help="nur Ordner-Überwachung (ohne Oberfläche)"); p.set_defaults(fn=cmd_watch)

    p = sub.add_parser("fill", help="bestimmte Datei(en) ausfüllen")
    p.add_argument("paths", nargs="+"); p.add_argument("--force", action="store_true", help="auch wenn schon ausgefüllt")
    p.set_defaults(fn=cmd_fill)

    p = sub.add_parser("scan", help="alle neuen (noch nicht bearbeiteten) Dateien ausfüllen")
    p.add_argument("--all", action="store_true", help="auch den Bestand von vor der Einrichtung")
    p.add_argument("--dry", action="store_true", help="nur anzeigen")
    p.set_defaults(fn=cmd_scan)

    p = sub.add_parser("status", help="Übersicht"); p.add_argument("-v", "--verbose", action="store_true"); p.set_defaults(fn=cmd_status)
    p = sub.add_parser("init", help="vorhandene Dateien als Bestand merken"); p.set_defaults(fn=cmd_init)

    a = ap.parse_args(argv)
    if a.root:
        C.ROOT = Path(a.root).expanduser().resolve()
    if not C.ROOT.is_dir():
        sys.exit(f"Berufsschulordner {C.ROOT} nicht gefunden")
    a.fn(a)


if __name__ == "__main__":
    main()
