"""Ordner-Überwachung: neue Arbeitsblätter/ZIPs im Berufsschulordner automatisch einreihen."""
from __future__ import annotations

import threading
import time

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
        if not event.is_directory and "/.schulablage" not in event.src_path:
            self.ev.set()


class Watcher(threading.Thread):
    def __init__(self, worker: Worker, log=print):
        super().__init__(daemon=True, name="schulablage-watch")
        self.worker, self.log = worker, log
        self.ev = threading.Event()
        self.seen: dict[str, tuple[int, float]] = {}

    def run(self):
        obs = Observer()
        obs.schedule(_Poke(self.ev), str(L.root()), recursive=True)
        obs.start()
        self.log(f"Überwache {L.root()}")
        last = 0.0
        while True:
            self.ev.wait(timeout=2)
            if self.ev.is_set() or time.time() - last > RESCAN_SECONDS or self.seen:
                self.ev.clear()
                last = time.time()
                self.scan()

    def scan(self):
        state = L.State()
        now = time.time()
        current = set()
        for p in L.pending(state):
            r = L.rel(p)
            current.add(r)
            try:
                st = p.stat()
            except FileNotFoundError:
                continue
            sig = (st.st_size, st.st_mtime)
            prev = self.seen.get(r)
            if prev != sig:
                self.seen[r] = sig
                continue
            if now - st.st_mtime >= STABLE_SECONDS and st.st_size > 0:
                self.log(f"Neue Datei erkannt: {r}")
                self.worker.submit(p)
                self.seen.pop(r, None)
        for r in list(self.seen):
            if r not in current:
                self.seen.pop(r)
