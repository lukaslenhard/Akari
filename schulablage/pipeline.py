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
from .claude_fill import FillError, Filler


def target_for(p: Path) -> tuple[Path, bool]:
    """Ziel der ausgefüllten Datei; zweiter Wert: liegt die Quelle schon in Originale/?"""
    parts = p.resolve().relative_to(L.root()).parts
    if C.ORIGINALE in parts:
        i = parts.index(C.ORIGINALE)
        topic = L.root().joinpath(*parts[:i], *parts[i + 1:-1])
        return topic / (p.stem + C.FILLED_MARK + ".pdf"), True
    return L.filled_name(p), False


def _spec_path(filled: Path) -> Path:
    return L.root() / C.STATE_DIRNAME / "specs" / (L.rel(filled).replace("/", "__") + ".json")


def process(p: Path, log=print, force: bool = False, filler: Filler | None = None) -> str:
    state = L.State()
    r = L.rel(p)
    suf = p.suffix.lower()

    if suf in C.ARCHIVES:
        files = L.extract_zip(p)
        log(f"ZIP entpackt: {len(files)} Datei(en) nach {L.rel(files[0].parent) if files else '–'}")
        state.set(r, "entpackt", f"{len(files)} Datei(en) entpackt")
        for f in files:
            if f.suffix.lower() in C.FILLABLE | C.CONVERTIBLE:
                try:
                    process(f, log, filler=filler)
                except Exception as e:  # eine kaputte Datei soll den Rest nicht aufhalten
                    log(f"Fehler bei {f.name}: {e}")
        return "entpackt"

    if suf not in C.FILLABLE | C.CONVERTIBLE:
        raise FillError(f"Dateityp {suf} wird nicht ausgefüllt")
    if L.is_filled(p):
        raise FillError("Das ist schon eine ausgefüllte Datei")

    dst, in_originale = target_for(p)
    if dst.exists() and not force:
        state.set(r, "ausgefuellt", "ausgefüllte Version existiert bereits")
        return "vorhanden"

    state.set(r, "in_arbeit")
    try:
        src = L.convert_to_pdf(p) if suf in C.CONVERTIBLE else p
        if suf in C.CONVERTIBLE:
            log(f"{p.name} mit LibreOffice in PDF umgewandelt")
        tmpdir = Path(tempfile.mkdtemp(prefix="schulablage-"))
        tmp_dst = tmpdir / dst.name
        result = (filler or Filler(log=log)).fill(str(src), str(tmp_dst), context=r)
        cost = result.cost_usd()
        cost_s = f"{cost:.2f} $" if cost is not None else "?"
        if not result.is_worksheet:
            state.set(r, "kein_arbeitsblatt", result.reason, kosten=cost_s)
            return "kein_arbeitsblatt"

        if dst.exists():  # neu ausfüllen → alte Version sichern
            bak = L.root() / C.STATE_DIRNAME / "backup" / time.strftime("%Y%m%d-%H%M%S") / L.rel(dst)
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), bak)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_dst), dst)
        shutil.rmtree(tmpdir, ignore_errors=True)
        moved = None if in_originale else L.move_to_originale(p)

        spec = _spec_path(dst)
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text(json.dumps({
            "quelle": L.rel(moved or p), "model": C.MODEL, "notes": result.notes, "usage": result.usage,
            "pruefrunden": result.rounds, "renderer": result.problems,
            "items": [i.model_dump() for i in result.items], "appendix": [a.model_dump() for a in result.appendix],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        state.data["files"].pop(r, None)
        state.set(L.rel(dst), "ausgefuellt", result.notes, kosten=cost_s, original=L.rel(moved or p))
        log(f"Fertig: {L.rel(dst)}" + (f" – Original → {L.rel(moved)}" if moved else "") + f" (≈ {cost_s})")
        if result.notes:
            log("Hinweis: " + result.notes)
        return "ausgefuellt"
    except Exception as e:
        if (state.get(r) or {}).get("status") == "in_arbeit":
            state.set(r, "fehler", str(e))
        raise


# ---------------------------------------------------------------- Warteschlange

class Job:
    _ids = itertools.count(1)

    def __init__(self, path: Path, force: bool):
        self.id = next(self._ids)
        self.path, self.force = path, force
        self.rel = L.rel(path)
        self.status = "wartet"
        self.log: list[str] = []
        self.created = time.strftime("%H:%M:%S")

    def to_dict(self):
        return {"id": self.id, "rel": self.rel, "status": self.status, "log": self.log[-40:], "created": self.created}


class Worker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="schulablage-worker")
        self.q: queue.Queue[Job] = queue.Queue()
        self.jobs: OrderedDict[int, Job] = OrderedDict()
        self.lock = threading.Lock()

    def busy(self) -> set[str]:
        with self.lock:
            return {j.rel for j in self.jobs.values() if j.status in ("wartet", "läuft")}

    def submit(self, path: Path, force: bool = False) -> Job:
        r = L.rel(path)
        with self.lock:
            for j in self.jobs.values():
                if j.rel == r and j.status in ("wartet", "läuft"):
                    return j
            job = Job(path, force)
            self.jobs[job.id] = job
            while len(self.jobs) > 200:
                self.jobs.popitem(last=False)
        if not force:
            L.State().set(r, "warteschlange")
        self.q.put(job)
        return job

    def run(self):
        while True:
            job = self.q.get()
            job.status = "läuft"

            def log(msg, job=job):
                job.log.append(time.strftime("%H:%M:%S ") + msg)
                print(f"[{job.rel}] {msg}", flush=True)
            try:
                job.status = process(job.path, log, job.force)
            except Exception as e:
                job.status = "fehler"
                log(f"FEHLER: {e}")
                if not isinstance(e, FillError):
                    traceback.print_exc()
                st = L.State()
                if (st.get(job.rel) or {}).get("status") in ("warteschlange", "in_arbeit"):
                    st.set(job.rel, "fehler", str(e))


def reset_stuck(state: L.State):
    """Nach einem Absturz hängengebliebene Einträge wieder freigeben."""
    for r, v in list(state.data["files"].items()):
        if v.get("status") in ("warteschlange", "in_arbeit"):
            state.data["files"].pop(r)
    state.save()
