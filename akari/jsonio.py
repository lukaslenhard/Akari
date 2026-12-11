"""JSON-Dateien lesen und atomar schreiben (temporäre Datei + rename, auf Wunsch nur für den Besitzer lesbar)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

_lock = threading.Lock()


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {} if default is None else default


def write_json(path: Path, data, private: bool = True, indent: int | None = 1):
    """Schreibt `data` so, dass nach einem Absturz entweder die alte oder die neue Datei vollständig da ist."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _lock:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=indent)
        os.replace(tmp, path)
