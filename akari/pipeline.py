"""Verarbeitung einzelner Dateien und eine Job-Warteschlange (ein Hintergrund-Thread)."""
from __future__ import annotations

import itertools
import json
import queue
import shutil
import tempfile
import threading
import time
import traceback
from collections import OrderedDict
from pathlib import Path

from . import config as C
from . import library as L
from .claude_fill import FillError, Filler, RetryableFillError
from .naming import ARTEN
from .organize import einordnen, umkategorisieren


def target_for(p: Path) -> tuple[Path, bool]:
    """Ziel der ausgefüllten Datei; zweiter Wert: liegt die Quelle schon in Originale/?"""
    if L.location(p).originale:
        return L.filled_target(p), True
    return L.filled_name(p), False


def _spec_path(filled: Path) -> Path:
    return L.state_dir() / "specs" / (L.rel(filled).replace("/", "__") + ".json")


def process(p: Path, log=print, force: bool = False, filler: Filler | None = None, thema: str | None = None,
            ask_client=None, on_move=None) -> str:
    """Neue Datei/neuer Ordner: einsortieren (Fach/Thema/Art/Titel) und Arbeitsblätter ausfüllen."""
    state = L.State()
    suf = p.suffix.lower()
    loc = L.location(p)
    moved_cb = on_move or (lambda _p: None)

    if p.is_file() and suf in C.ARCHIVES:
        return _process_zip(p, log, filler, ask_client, on_move)

    if L.is_filled(p):
        raise FillError("Das ist schon eine ausgefüllte Datei")

    # explizites (Neu-)Ausfüllen eines Originals oder eines schon einsortierten Blatts
    if loc.originale or (force and loc.sorted):
        return fill_file(p, log, force, filler, on_move=moved_cb)

    known = (state.get(L.rel(p)) or {}).get("art")
    if not loc.sorted or (not known and not L.is_topic_name(p.name)):
        r = L.rel(p)
        try:
            p, kat = einordnen(p, log, thema_fest=thema, client=ask_client)
        except Exception as e:
            if (state.get(r) or {}).get("status") == "warteschlange":
                state.set(r, "fehler", f"Einsortieren fehlgeschlagen: {e}")
            raise
        moved_cb(p)
    else:
        kat = L.art_of(p, state)

    if kat == "arbeitsblatt" and p.is_file() and suf in C.FILLABLE | C.CONVERTIBLE:
        return fill_file(p, log, force, filler, on_move=moved_cb)
    state.set(L.rel(p), "einsortiert", f"als {ARTEN[kat]}", art=kat)
    return "einsortiert"


def _process_zip(zp: Path, log, filler, ask_client, on_move) -> str:
    state = L.State()
    loc = L.location(zp)
    tmp = L.state_dir() / "entpackt" / zp.stem
    d = L.extract_zip(zp, tmp)
    files = [f for f in d.rglob("*") if f.is_file()]
    log(f"ZIP entpackt: {len(files)} Datei(en)")
    zr = L.rel(zp)
    if loc.fach:
        zdest = L.move(zp, loc.fach / C.ORIGINALE / "ZIP-Archive" / zp.name)
    else:
        zdest = L.move(zp, L.state_dir() / "zips" / zp.name)
    state.pop(zr)
    state.set(L.rel(zdest), "entpackt", f"{len(files)} Datei(en) entpackt")
    hint = loc.fach
    if L._only_docs(d):
        for f in sorted(files):
            try:
                new, kat = einordnen(f, log, fach_hint=hint, client=ask_client)
                hint = hint or L.location(new).fach
                if kat == "arbeitsblatt" and new.suffix.lower() in C.FILLABLE | C.CONVERTIBLE:
                    fill_file(new, log, False, filler)
                else:
                    state.set(L.rel(new), "einsortiert", f"als {ARTEN[kat]}", art=kat)
            except Exception as e:  # eine kaputte Datei soll den Rest nicht aufhalten
                log(f"Fehler bei {f.name}: {e}")
    else:  # Software/Code-Paket → als Ganzes einsortieren
        new, kat = einordnen(d, log, fach_hint=hint, client=ask_client)
        state.set(L.rel(new), "einsortiert", f"als {ARTEN[kat]}", art=kat)
    shutil.rmtree(L.state_dir() / "entpackt", ignore_errors=True)
    return "entpackt"


def fill_file(p: Path, log=print, force: bool = False, filler: Filler | None = None, on_move=None) -> str:
    state = L.State()
    r = L.rel(p)
    suf = p.suffix.lower()
    if suf not in C.FILLABLE | C.CONVERTIBLE:
        raise FillError(f"Dateityp {suf} wird nicht ausgefüllt")
    dst, in_originale = target_for(p)
    if dst.exists() and not force:
        state.set(r, "ausgefuellt", "ausgefüllte Version existiert bereits")
        return "vorhanden"

    state.set(r, "in_arbeit")
    try:
        with tempfile.TemporaryDirectory(prefix="akari-") as td:  # Umwandlung + Zwischenergebnis, wird immer gelöscht
            src = L.convert_to_pdf(p, Path(td) / "conv") if suf in C.CONVERTIBLE else p
            if suf in C.CONVERTIBLE:
                log(f"{p.name} mit LibreOffice in PDF umgewandelt")
            tmp_dst = Path(td) / dst.name
            result = (filler or Filler(log=log)).fill(str(src), str(tmp_dst), context=r)
            cost = result.cost_usd()
            cost_s = "Abo" if result.backend == "abo" else (f"{cost:.2f} $" if cost is not None else "?")
            if not result.is_worksheet:
                if not in_originale:
                    log("Kein Arbeitsblatt → als Skript markiert")
                state.set(r, "kein_arbeitsblatt", result.reason, kosten=cost_s, art="skript")
                return "kein_arbeitsblatt"

            if dst.exists():  # neu ausfüllen → alte Version sichern
                bak = L.state_dir() / "backup" / time.strftime("%Y%m%d-%H%M%S") / L.rel(dst)
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), bak)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp_dst), dst)

        # Ab hier existiert die ausgefüllte Datei – Folgefehler dürfen sie nicht als „fehler“ markieren.
        moved = None
        if not in_originale:
            try:
                moved = L.move_to_originale(p)
            except Exception as e:
                log(f"Original konnte nicht nach Originale/ verschoben werden: {e}")
        state.data["files"].pop(r, None)
        note = result.notes
        if result.unverified:
            note = "⚠ Nicht geprüft – Prüfrunde abgebrochen (" + result.unverified[:160] + ")" + (". " + note if note else "")
            log("Hinweis: ausgefüllt, aber nicht geprüft – bei Bedarf „Neu ausfüllen“")
        state.set(L.rel(dst), "ausgefuellt", note, kosten=cost_s, original=L.rel(moved or p), art="arbeitsblatt")

        spec = _spec_path(dst)
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text(json.dumps({
            "quelle": L.rel(moved or p), "backend": result.backend,
            "model": C.MODEL if result.backend == "api" else C.ABO_MODEL, "notes": result.notes, "usage": result.usage,
            "pruefrunden": result.rounds, "ungeprueft": result.unverified or None, "renderer": result.problems,
            "items": [i.model_dump() for i in result.items], "appendix": [a.model_dump() for a in result.appendix],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        if on_move:
            on_move(dst)
        log(f"Fertig: {L.rel(dst)}" + (f" – Original → {L.rel(moved)}" if moved else "") + (" (über das Abo)" if cost_s == "Abo" else f" (≈ {cost_s})"))
        if result.notes:
            log("Hinweis: " + result.notes)
        return "ausgefuellt"
    except Exception as e:
        if (state.get(r) or {}).get("status") == "in_arbeit":
            state.set(r, "fehler", str(e))
        raise


# ---------------------------------------------------------------- Warteschlange

def _zusammenfassung(p: Path, log, **_):
    from .summary import summarize
    summarize(p, log)


def _einordnen(p: Path, log, entfernen: bool = False, **_):
    from .organize import neu_einordnen
    neu_einordnen(p, entfernen=entfernen, log=log)


def _praesentation(p: Path, log, **opts):
    from .praesentation import erstellen
    erstellen(p, log, **opts)


def _vortrag(p: Path, log, **_):
    from .praesentation import vortrag
    vortrag(p, log)


# Aufträge außer dem Ausfüllen: Art → Funktion(pfad, log, **opts)
TASKS = {"zusammenfassung": _zusammenfassung, "einordnen": _einordnen, "praesentation": _praesentation, "vortrag": _vortrag}

class Job:
    _ids = itertools.count(1)

    def __init__(self, path: Path, force: bool, thema: str | None = None, attempt: int = 0, kind: str = "ausfuellen",
                 opts: dict | None = None):
        self.id = next(self._ids)
        self.path, self.force, self.thema, self.attempt, self.kind = path, force, thema, attempt, kind
        self.opts = opts or {}
        self.root = L.root()
        self.rel = L.rel(path)
        self.status = "wartet"
        self.log: list[str] = []
        self.created = time.strftime("%H:%M:%S")

    def to_dict(self):
        return {"id": self.id, "rel": self.rel, "kind": self.kind, "status": self.status, "log": self.log[-40:], "created": self.created}


class Worker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="akari-worker")
        self.q: queue.Queue[Job] = queue.Queue()
        self.jobs: OrderedDict[int, Job] = OrderedDict()
        self.lock = threading.Lock()

    def busy(self) -> set[str]:
        """In Arbeit befindliche Dateien der aktuellen Ablage."""
        r = L.root()
        with self.lock:
            return {j.rel for j in self.jobs.values() if j.status in ("wartet", "läuft") and j.root == r}

    def jobs_for_root(self) -> list[dict]:
        r = L.root()
        with self.lock:
            return [j.to_dict() for j in reversed(self.jobs.values()) if j.root == r]

    def submit(self, path: Path, force: bool = False, thema: str | None = None, attempt: int = 0,
               kind: str = "ausfuellen", opts: dict | None = None) -> Job:
        r = L.rel(path)
        with self.lock:
            for j in self.jobs.values():
                if j.rel == r and j.kind == kind and j.root == L.root() and j.status in ("wartet", "läuft"):
                    return j
            job = Job(path, force, thema, attempt, kind, opts)
            self.jobs[job.id] = job
            while len(self.jobs) > 200:
                self.jobs.popitem(last=False)
        if not force and kind == "ausfuellen":
            L.State().set(r, "warteschlange")
        self.q.put(job)
        return job

    def run(self):
        while True:
            job = self.q.get()
            with L.use_root(job.root):
                self._run(job)

    def _run(self, job: Job):
        job.status = "läuft"

        def log(msg, job=job):
            job.log.append(time.strftime("%H:%M:%S ") + msg)
            print(f"[{job.rel}] {msg}", flush=True)
        orig_rel = job.rel

        def moved(newp, job=job):
            job.rel = L.rel(newp)
        try:
            if job.kind in TASKS:
                TASKS[job.kind](job.path, log, **job.opts)
                job.status = "fertig"
            else:
                job.status = process(job.path, log, job.force, thema=job.thema, on_move=moved)
        except Exception as e:
            job.status = "fehler"
            log(f"FEHLER: {e}")
            if not isinstance(e, FillError):
                traceback.print_exc()
            st = L.State()
            msg = str(e)
            retry = isinstance(e, RetryableFillError) and job.attempt < len(C.RETRY_MINUTES)
            if retry:
                mins = C.RETRY_MINUTES[job.attempt]
                when = time.strftime("%H:%M", time.localtime(time.time() + mins * 60))
                msg += f" – neuer Versuch um {when} ({job.attempt + 1}/{len(C.RETRY_MINUTES)})"
                log(f"Verbindungsproblem – automatischer neuer Versuch um {when}")
            elif isinstance(e, RetryableFillError):
                msg += " – keine weiteren automatischen Versuche, bitte „Ausfüllen“ klicken"
            for r in {orig_rel, job.rel}:   # fill_file hat evtl. schon „fehler“ gesetzt – Hinweis ergänzen
                if (st.get(r) or {}).get("status") in ("warteschlange", "in_arbeit", "fehler"):
                    st.set(r, "fehler", msg)
            if retry:
                t = threading.Timer(mins * 60, self._retry, args=(job,))
                t.daemon = True
                t.start()

    def _retry(self, job: Job):
        """Nach Verbindungsfehler: nur erneut einreihen, wenn die Datei noch da ist und weiter auf Fehler steht."""
        with L.use_root(job.root):
            p = L.root() / job.rel
            if job.kind in TASKS:
                if p.exists():
                    self.submit(p, force=True, attempt=job.attempt + 1, kind=job.kind, opts=job.opts)
                return
            if not p.exists() or (L.State().get(job.rel) or {}).get("status") != "fehler":
                return  # inzwischen erledigt, verschoben oder von Hand neu gestartet
            self.submit(p, force=job.force, thema=None, attempt=job.attempt + 1)


def reset_stuck(state: L.State):
    """Nach einem Absturz hängengebliebene Einträge wieder freigeben."""
    for r, v in list(state.data["files"].items()):
        if v.get("status") in ("warteschlange", "in_arbeit"):
            state.data["files"].pop(r)
    state.save()
