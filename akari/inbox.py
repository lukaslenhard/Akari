"""Drop-Fenster: hochgeladene Dateien warten in .akari/neu/<id>/, bis die Person den Vorschlag
(Fach, Thema, Art, Titel) bestätigt oder geändert hat – dann ablegen und ggf. ausfüllen."""
from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

from . import config as C
from . import library as L
from .organize import ablegen, vorschlagen, ziel

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="akari-vorschlag")
_lock = threading.RLock()


def _dir() -> Path:
    return L.state_dir() / "neu"


def _meta(item_dir: Path) -> dict:
    return json.loads((item_dir / "meta.json").read_text(encoding="utf-8"))


def _write(item_dir: Path, meta: dict):
    with _lock:
        tmp = item_dir / "meta.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(item_dir / "meta.json")


def path_of(item_id: str) -> Path:
    d = _dir() / item_id
    if not (len(item_id) == 12 and item_id.isalnum()) or not (d / "meta.json").exists():
        raise KeyError(item_id)
    m = _meta(d)
    return d / "inhalt" / m["datei"]


def _new_item(name: str) -> Path:
    item_id = secrets.token_hex(6)
    d = _dir() / item_id
    (d / "inhalt").mkdir(parents=True)
    return d


def _register(d: Path, path: Path, vorschlag_fn) -> dict:
    meta = {"id": d.name, "name": path.name, "datei": path.name, "ordner": path.is_dir(),
            "status": "analysiert", "vorschlag": None, "fehler": None, "erstellt": time.strftime("%H:%M:%S"),
            "viewable": path.is_file() and path.suffix.lower() in L.VIEWABLE,
            "fillable": path.is_file() and path.suffix.lower() in C.FILLABLE | C.CONVERTIBLE}
    _write(d, meta)
    vorschlag_fn(d)
    return meta


def add(filename: str, stream: BinaryIO, fach: str | None = None, vorschlag_client=None) -> list[dict]:
    """Datei speichern; ZIPs werden entpackt (jede Datei bzw. ein Software-Bündel ein Eintrag)."""
    name = Path(filename or "datei").name
    if not name or name.startswith("."):
        raise ValueError("ungültiger Dateiname")
    d = _new_item(name)
    dest = d / "inhalt" / name
    size, limit = 0, C.MAX_UPLOAD_MB * 1024 * 1024
    with open(dest, "wb") as fh:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                fh.close()
                shutil.rmtree(d)
                raise ValueError(f"{name} ist zu groß (max. {C.mb_text(C.MAX_UPLOAD_MB)})")
            fh.write(chunk)
    root = L.root()

    def start(item_dir: Path):
        _pool.submit(_suggest, root, item_dir, fach, vorschlag_client)

    if dest.suffix.lower() not in C.ARCHIVES:
        return [_register(d, dest, start)]
    # ZIP: entpacken, Inhalt einzeln anbieten
    try:
        out = L.extract_zip(dest, d / "entpackt")
    except ValueError:
        shutil.rmtree(d, ignore_errors=True)
        raise
    items = []
    files = [f for f in sorted(out.rglob("*")) if f.is_file()]
    groups = [out] if not L._only_docs(out) else files
    for src in groups:
        nd = _new_item(src.name)
        target = nd / "inhalt" / (Path(name).stem if src == out else src.name)
        shutil.move(str(src), target)
        items.append(_register(nd, target, start))
    shutil.rmtree(d, ignore_errors=True)
    return items


# ------------------------------------------------ Upload in Stücken (Cloudflare lässt nur 100 MB pro Anfrage durch)
_UPLOAD_ID = re.compile(r"^[0-9a-f]{16,64}$")
_chunk_lock = threading.Lock()
STALE_UPLOAD = 24 * 3600


def _parts() -> Path:
    d = L.state_dir() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_chunk(upload_id: str, index: int, total: int, filename: str, stream: BinaryIO,
              fach: str | None = None, vorschlag_client=None) -> list[dict] | None:
    """Ein Stück einer großen Datei anhängen. Nach dem letzten Stück wie `add` verarbeiten (liefert die Einträge)."""
    if not _UPLOAD_ID.match(upload_id or ""):
        raise ValueError("ungültige Upload-ID")
    if not (0 <= index < total <= 100_000):
        raise ValueError("ungültige Stücknummer")
    name = Path(filename or "datei").name
    limit = C.MAX_UPLOAD_MB * 1024 * 1024
    d = _parts()
    part, meta_f = d / f"{upload_id}.part", d / f"{upload_id}.json"
    with _chunk_lock:
        if index == 0:
            now = time.time()
            for old in d.iterdir():  # abgebrochene Uploads wegräumen
                if now - old.stat().st_mtime > STALE_UPLOAD:
                    old.unlink(missing_ok=True)
            part.write_bytes(b"")
            meta = {"next": 0, "name": name, "total": total}
        else:
            try:
                meta = json.loads(meta_f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise ValueError("Upload unterbrochen – bitte die Datei erneut hochladen")
            if meta["next"] != index or meta["total"] != total or meta["name"] != name:
                raise ValueError("Upload unterbrochen – bitte die Datei erneut hochladen")
        size = part.stat().st_size
        with open(part, "ab") as fh:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    fh.close()
                    part.unlink(missing_ok=True); meta_f.unlink(missing_ok=True)
                    raise ValueError(f"{name} ist zu groß (max. {C.mb_text(C.MAX_UPLOAD_MB)})")
                fh.write(chunk)
        meta["next"] = index + 1
        meta_f.write_text(json.dumps(meta), encoding="utf-8")
        if index < total - 1:
            return None
        meta_f.unlink(missing_ok=True)
    try:
        with open(part, "rb") as fh:
            return add(name, fh, fach=fach, vorschlag_client=vorschlag_client)
    finally:
        part.unlink(missing_ok=True)


def _suggest(root: Path, d: Path, fach: str | None, client):
    with L.use_root(root):
        meta = _meta(d)
        p = d / "inhalt" / meta["datei"]
        try:
            v = vorschlagen(p, log=lambda m: None, fach_fest=fach or None, name=meta["name"], client=client)
            meta.update(status="bereit", vorschlag=v)
        except Exception as e:
            meta.update(status="fehler", fehler=str(e),
                        vorschlag={"fach": fach or "", "thema": "", "thema_neu": True, "art": "arbeitsblatt",
                                   "titel": Path(meta["name"]).stem.replace("_", " "), "begruendung": ""})
        if (d / "meta.json").exists():
            _write(d, meta)


def listing() -> list[dict]:
    if not _dir().is_dir():
        return []
    out = []
    for d in sorted(_dir().iterdir(), key=lambda x: x.stat().st_mtime):
        if (d / "meta.json").exists():
            m = _meta(d)
            if m.get("vorschlag"):
                try:
                    m["ziel"] = vorschau(d.name, m["vorschlag"])
                except Exception:
                    m["ziel"] = None
            out.append(m)
    return out


def vorschau(item_id: str, wahl: dict) -> dict:
    """Ziel ohne zu verschieben – für die Anzeige „landet in …“."""
    p = path_of(item_id)
    if not wahl.get("fach") or not wahl.get("thema") or not wahl.get("titel"):
        return {"pfad": None}
    z = ziel(p, wahl)
    return {"pfad": z["pfad"].relative_to(L.root()).as_posix(), "neu_fach": z["neu_fach"], "neu_thema": z["neu_thema"]}


def discard(item_id: str):
    path_of(item_id)
    shutil.rmtree(_dir() / item_id)


def commit(item_id: str, wahl: dict, ausfuellen: bool, worker) -> dict:
    """Ablegen wie gewählt; optional direkt ausfüllen lassen (nur Arbeitsblätter)."""
    p = path_of(item_id)
    for k in ("fach", "thema", "titel"):
        if not str(wahl.get(k, "")).strip():
            raise ValueError(f"{k.capitalize()} fehlt")
    new = ablegen(p, wahl, log=lambda m: None)
    shutil.rmtree(_dir() / item_id, ignore_errors=True)
    state = L.State()
    out = {"rel": L.rel(new)}
    if ausfuellen and wahl["art"] == "arbeitsblatt" and new.is_file() and new.suffix.lower() in C.FILLABLE | C.CONVERTIBLE:
        out["job"] = worker.submit(new, force=True).to_dict()
    else:
        state.set(L.rel(new), "einsortiert", "über das Drop-Fenster abgelegt", art=wahl["art"])
    return out
