"""Ordner-Überwachung: neue Arbeitsblätter/ZIPs im Berufsschulordner automatisch einreihen."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from . import library as L
from .pipeline import Worker

STABLE_SECONDS = 4      # Datei muss so lange unverändert sein (Download/Kopie fertig)
RESCAN_SECONDS = 60     # Sicherheitsnetz, falls ein Ereignis verloren geht


class _Poke(FileSystemEventHandler):
    def __init__(self, ev: threading.Event):
        self.ev = ev

    def on_any_event(self, event):
        if "/.akari" not in event.src_path:
            self.ev.set()


class Watcher(threading.Thread):
    def __init__(self, worker: Worker, log=print, root: Path | None = None):
        super().__init__(daemon=True, name="akari-watch")
        self.worker, self.log = worker, log
        self.root = Path(root or L.root()).resolve()
        self.ev = threading.Event()
        self.seen: dict[str, tuple[int, float]] = {}

    def run(self):
        obs = Observer()
        self.root.mkdir(parents=True, exist_ok=True)
        obs.schedule(_Poke(self.ev), str(self.root), recursive=True)
        obs.start()
        self.log(f"Überwache {self.root}")
        last = 0.0
        while True:
            self.ev.wait(timeout=2)
            if self.ev.is_set() or time.time() - last > RESCAN_SECONDS or self.seen:
                self.ev.clear()
                last = time.time()
                try:
                    self.scan()
                except Exception as e:  # ein Fehler darf die Überwachung nicht beenden
                    self.log(f"Überwachung: Fehler beim Durchsuchen: {e}")

    def scan(self):
        with L.use_root(self.root):
            self._scan()

    def _scan(self):
        state = L.State()
        now = time.time()
        current = set()
        for p in L.pending(state):
            r = L.rel(p)
            current.add(r)
            try:
                if p.is_dir():
                    fs = [f.stat() for f in p.rglob("*") if f.is_file()]
                    st_m = max([f.st_mtime for f in fs] + [p.stat().st_mtime])
                    sig, size = (len(fs), st_m), len(fs)
                else:
                    st = p.stat()
                    sig, st_m, size = (st.st_size, st.st_mtime), st.st_mtime, st.st_size
            except FileNotFoundError:
                continue
            if size == 0:  # leere Datei/Ordner: erst beobachten, wenn Inhalt kommt (Ereignis oder Sicherheits-Scan)
                self.seen.pop(r, None)
                continue
            prev = self.seen.get(r)
            if prev != sig:
                self.seen[r] = sig
                continue
            if now - st_m >= STABLE_SECONDS:
                self.log(f"Neue Datei erkannt: {r}")
                self.worker.submit(p)
                self.seen.pop(r, None)
        for r in list(self.seen):
            if r not in current:
                self.seen.pop(r)
