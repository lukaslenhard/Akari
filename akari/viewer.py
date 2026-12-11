"""Seiten als Bilder für den Viewer im Browser (mit Cache in .akari/cache)."""
from __future__ import annotations

import hashlib
import threading
import uuid
from pathlib import Path

import pymupdf

from . import config as C
from . import library as L

_lock = threading.Lock()


def _cache() -> Path:
    d = L.root() / C.STATE_DIRNAME / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(p: Path, *extra) -> str:
    st = p.stat()
    raw = f"{L.rel(p)}|{st.st_mtime_ns}|{st.st_size}|" + "|".join(map(str, extra))
    return hashlib.sha1(raw.encode()).hexdigest()


def as_pdf(p: Path) -> Path:
    """PDF direkt; Office-Dateien einmalig per LibreOffice umgewandelt (gecacht)."""
    if p.suffix.lower() == ".pdf":
        return p
    out = _cache() / f"{_key(p)}.pdf"
    with _lock:
        if not out.exists():
            pdf = L.convert_to_pdf(p, _cache() / "conv")
            pdf.replace(out)
    return out


def page_sizes(p: Path) -> list[list[float]]:
    with pymupdf.open(as_pdf(p)) as d:
        return [[round(pg.rect.width, 1), round(pg.rect.height, 1)] for pg in d]


def render(p: Path, page: int, width: int) -> Path:
    width = int(round(width / 100) * 100)  # wenige Stufen → besserer Cache
    out = _cache() / f"{_key(p, page, width)}.png"
    if not out.exists():
        with pymupdf.open(as_pdf(p)) as d:
            pg = d[page]
            zoom = width / pg.rect.width
            pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            tmp = out.with_suffix(f".{uuid.uuid4().hex}.tmp")  # eigener Name je Anfrage (parallele Aufrufe)
            try:
                pix.save(str(tmp), output="png")
                tmp.replace(out)
            finally:
                tmp.unlink(missing_ok=True)
    return out
