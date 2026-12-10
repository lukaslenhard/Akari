"""Kommandozeile / lokaler Client."""
from __future__ import annotations

import argparse
import json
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
    total: dict[str, int] = {}
    for f in L.tree(state):
        counts: dict[str, int] = {}
        for t in f["themen"]:
            for d in t["dateien"]:
                key = d["status"] if d["art"] == "arbeitsblatt" else d["art"]
                counts[key] = counts.get(key, 0) + 1
                total[key] = total.get(key, 0) + 1
        info = ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "leer"
        print(f"{f['name']:<18} {len([t for t in f['themen'] if t['sortiert']]):>2} Themen   {info}")
        if a.verbose:
            for t in f["themen"]:
                print(f"    {t['name'] or '(lose)'}" + (f"  [{t['lehrjahr']}. LJ]" if t.get("lehrjahr") else ""))
                for d in t["dateien"]:
                    print(f"        [{d['art'][:5]}|{d['status']}] {d['filled'] or d['rel']}")
    print("\nGesamt: " + ", ".join(f"{v} {k}" for k, v in sorted(total.items())))


NAMES = {"auto": "automatisch (erst Abo, bei Problemen API)", "abo": "Claude-Abo über Claude Code (keine Extrakosten)",
         "api": "Claude API (extra abgerechnet über die Claude Console)"}


def cmd_backend(a):
    from . import settings
    if a.wert:
        settings.set_backend(a.wert)
    i = settings.info()
    print(f"Ausfüllen über: {NAMES[i['backend']]}" + ("  (fest per AKARI_BACKEND/--backend)" if i["locked"] else ""))
    print(f"  Claude Code (Abo): {'gefunden' if i['abo'] else 'nicht installiert'}")
    print(f"  Claude API:        {'Zugangsdaten vorhanden' if i['api'] else 'keine Zugangsdaten (ant auth login)'}")
    print(f"  Reihenfolge:       {' → '.join(i['reihenfolge'])}")


def cmd_ordnen(a):
    from . import organize as O
    state = _ensure_state()
    if a.undo:
        js = sorted((L.state_dir() / "journal").glob("*.json"), key=lambda j: j.stat().st_mtime)
        js = [j for j in js if not j.name.endswith(".rueckgaengig.json")]
        if not js:
            sys.exit("Kein Journal zum Rückgängigmachen gefunden.")
        for j in (js if a.undo == "alle" else js[-1:]):
            print(f"Rückgängig: {j.name}")
            O.undo(j)
        return
    faecher = [f for f in L.faecher() if not a.faecher or any(x.lower() == f.name.lower() for x in a.faecher)]
    plandir = L.state_dir() / "plaene"
    plandir.mkdir(parents=True, exist_ok=True)
    for f in faecher:
        pf = plandir / f"{f.name}.json"
        if a.apply and pf.exists() and not a.neu:
            pl = json.loads(pf.read_text(encoding="utf-8"))
        else:
            pl = O.plan(f)
            pf.write_text(json.dumps(pl, ensure_ascii=False, indent=1), encoding="utf-8")
        print(O.describe(pl))
        if a.apply:
            O.apply(pl)
            pf.unlink(missing_ok=True)
    if a.apply:
        n = L.baseline(state)
        print(f"Fertig. {n} weitere Datei(en) als Bestand gemerkt. Rückgängig: akari ordnen --undo")
    else:
        print(f"\nNur Plan (gespeichert in {L.rel(plandir)}). Ausführen: akari ordnen --apply [Fach …]")


def cmd_umstellen(a):
    from . import migrate
    if not migrate.needed():
        print("Nichts umzustellen – die Ablage hat schon das Akari-Schema.")
        return
    migrate.run(apply=a.apply)
    if a.apply:
        n = L.baseline(L.State())
        print(f"Fertig. {n} weitere Datei(en) als Bestand gemerkt. Rückgängig: akari ordnen --undo alle")
    else:
        print("\nNur angezeigt. Ausführen (Dienst vorher stoppen!): akari umstellen --apply")


def cmd_user(a):
    import getpass
    from . import users
    if a.aktion == "list":
        for u in users.all_users():
            print(f"{u.name:<20} {'Admin ' if u.admin else '      '} {u.anzeigename:<22} {u.root}")
        return
    if not a.name:
        sys.exit("Benutzername fehlt")
    if a.aktion == "del":
        users.delete(a.name); print("gelöscht (Dateien bleiben liegen)"); return
    pw = getpass.getpass("Passwort (min. 8 Zeichen): ")
    if pw != getpass.getpass("Wiederholen: "):
        sys.exit("Passwörter stimmen nicht überein")
    try:
        if a.aktion == "add":
            u = users.create(a.name, pw, admin=a.admin, root=Path(a.ablage) if a.ablage else None, anzeigename=a.anzeigename or "")
            print(f"Konto {u.name} angelegt – Ablage: {u.root}")
        else:
            users.set_password(a.name, pw); print("Passwort geändert")
    except ValueError as e:
        sys.exit(str(e))


def cmd_db(a):
    from . import db
    st = db.status()
    print(f"Datenbank: {st['url']}  (Schema v{st['schema']})")
    for k, v in st["zeilen"].items():
        print(f"  {k:<10} {v:>6} Zeilen")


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
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0', '::') else host}:{port}/"
    print(f"Akari läuft auf {url}", flush=True)
    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(watch=watch), host=host, port=port, log_level="warning")


def cmd_app(a):
    _serve("127.0.0.1", a.port, watch=True, open_browser=not a.no_browser)


def cmd_serve(a):
    _serve(a.host, a.port, watch=a.watch, open_browser=False)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="akari", description="Berufsschuldateien verwalten und neue Arbeitsblätter mit Claude ausfüllen.")
    ap.add_argument("--root", help=f"Ablage-Ordner (Standard: {C.ROOT}, oder AKARI_ROOT)")
    ap.add_argument("--user", help="mit der Ablage dieses Kontos arbeiten")
    ap.add_argument("--backend", choices=["auto", "abo", "api"],
                    help="nur für diesen Aufruf: abo = Claude Code mit deinem Abo, api = Claude API (extra abgerechnet)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("app", help="lokale App: Oberfläche im Browser + Ordner-Überwachung")
    p.add_argument("--port", type=int, default=8765); p.add_argument("--no-browser", action="store_true")
    p.set_defaults(fn=cmd_app)

    p = sub.add_parser("serve", help="Web-App für Server/Netzwerk (Anmeldung mit Konten)")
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
    p = sub.add_parser("backend", help="Ausfüll-Weg anzeigen oder dauerhaft setzen: auto | abo | api")
    p.add_argument("wert", nargs="?", choices=["auto", "abo", "api"]); p.set_defaults(fn=cmd_backend)
    p = sub.add_parser("ordnen", help="vorhandene Dateien eines/aller Fächer nach dem Namensschema neu ordnen")
    p.add_argument("faecher", nargs="*", help="z. B. '2. Lehrjahr/ITS' oder 'ITS' (Standard: alle)")
    p.add_argument("--apply", action="store_true", help="gespeicherten Plan ausführen (ohne: nur planen und anzeigen)")
    p.add_argument("--neu", action="store_true", help="mit --apply: Plan neu erstellen statt gespeicherten zu nehmen")
    p.add_argument("--undo", nargs="?", const="letzte", choices=["letzte", "alle"], help="letztes (oder alle) Neuordnen rückgängig")
    p.set_defaults(fn=cmd_ordnen)
    p = sub.add_parser("init", help="vorhandene Dateien als Bestand merken"); p.set_defaults(fn=cmd_init)
    p = sub.add_parser("db", help="Datenbank-Verbindung und Inhalt prüfen (PostgreSQL)"); p.set_defaults(fn=cmd_db)
    p = sub.add_parser("umstellen", help="alte Ablage (Lehrjahr-/Kategorie-Ordner) auf das Akari-Schema umstellen")
    p.add_argument("--apply", action="store_true"); p.set_defaults(fn=cmd_umstellen)
    p = sub.add_parser("user", help="Konten verwalten: list | add NAME | passwd NAME | del NAME")
    p.add_argument("aktion", choices=["list", "add", "passwd", "del"]); p.add_argument("name", nargs="?")
    p.add_argument("--admin", action="store_true"); p.add_argument("--ablage", help="Ordner der Ablage (Standard: eigener Ordner)")
    p.add_argument("--anzeigename"); p.set_defaults(fn=cmd_user)

    a = ap.parse_args(argv)
    if a.root:
        C.ROOT = Path(a.root).expanduser().resolve()
    if a.user:
        from . import users
        u = users.get(a.user)
        if not u:
            sys.exit(f"Konto {a.user!r} gibt es nicht")
        C.ROOT = u.root
    if a.backend:
        C.BACKEND = a.backend
    if a.fn not in (cmd_user, cmd_app, cmd_serve, cmd_db) and not C.ROOT.is_dir():
        sys.exit(f"Berufsschulordner {C.ROOT} nicht gefunden")
    from .db import DatabaseNotConfigured
    try:
        a.fn(a)
    except DatabaseNotConfigured as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
