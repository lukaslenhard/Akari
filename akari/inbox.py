"""Drop-Fenster: hochgeladene Dateien warten in .akari/neu/<id>/ (Angaben in der Tabelle eingang), bis die Person den Vorschlag
(Fach, Thema, Art, Titel) bestätigt oder geändert hat – dann ablegen und ggf. ausfüllen."""
from __future__ import annotations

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

MAX_UPLOAD = 150 * 1024 * 1024
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="akari-vorschlag")
_lock = threading.RLock()


def _dir() -> Path:
    return L.state_dir() / "neu"


_COLS = ("id", "name", "datei", "ordner", "status", "vorschlag", "fehler", "erstellt", "viewable", "fillable")


def _meta(item_id: str) -> dict | None:
    from sqlalchemy import select
    from . import db
    t = db.eingang
    with db.engine().connect() as c:
        r = c.execute(select(t).where(t.c.id == item_id, t.c.ablage_id == L.ablage())).mappings().first()
    return {k: r[k] for k in _COLS} if r else None


def _write(meta: dict, ablage_id: int | None = None):
    from . import db
    with _lock, db.engine().begin() as c:
        db.upsert(c, db.eingang, {**{k: meta.get(k) for k in _COLS}, "ablage_id": ablage_id or L.ablage()}, ["id"])


def _delete(item_id: str):
    from . import db
    with db.engine().begin() as c:
        c.execute(db.eingang.delete().where(db.eingang.c.id == item_id, db.eingang.c.ablage_id == L.ablage()))


def path_of(item_id: str) -> Path:
    if not (len(item_id) == 12 and item_id.isalnum()):
        raise KeyError(item_id)
    m = _meta(item_id)
    if not m:
        raise KeyError(item_id)
    return _dir() / item_id / "inhalt" / m["datei"]


def _new_item(name: str) -> Path:
    item_id = secrets.token_hex(6)
    d = _dir() / item_id
    (d / "inhalt").mkdir(parents=True)
    return d


def _register(d: Path, path: Path, vorschlag_fn) -> dict:
    meta = {"id": d.name, "name": path.name, "datei": path.name, "ordner": path.is_dir(),
            "status": "analysiert", "vorschlag": None, "fehler": None, "erstellt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "viewable": path.is_file() and path.suffix.lower() in L.VIEWABLE,
            "fillable": path.is_file() and path.suffix.lower() in C.FILLABLE | C.CONVERTIBLE}
    _write(meta)
    vorschlag_fn(d)
    return meta


def add(filename: str, stream: BinaryIO, fach: str | None = None, vorschlag_client=None) -> list[dict]:
    """Datei speichern; ZIPs werden entpackt (jede Datei bzw. ein Software-Bündel ein Eintrag)."""
    name = Path(filename or "datei").name
    if not name or name.startswith("."):
        raise ValueError("ungültiger Dateiname")
    d = _new_item(name)
    dest = d / "inhalt" / name
    size = 0
    with open(dest, "wb") as fh:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD:
                fh.close()
                shutil.rmtree(d)
                raise ValueError(f"{name} ist zu groß (max. 150 MB)")
            fh.write(chunk)
    root = L.root()

    def start(item_dir: Path):
        _pool.submit(_suggest, root, item_dir.name, fach, vorschlag_client)

    if dest.suffix.lower() not in C.ARCHIVES:
        return [_register(d, dest, start)]
    # ZIP: entpacken, Inhalt einzeln anbieten
    out = L.extract_zip(dest, d / "entpackt")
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


def _suggest(root: Path, item_id: str, fach: str | None, client):
    with L.use_root(root):
        meta = _meta(item_id)
        if not meta:
            return
        p = _dir() / item_id / "inhalt" / meta["datei"]
        try:
            v = vorschlagen(p, log=lambda m: None, fach_fest=fach or None, name=meta["name"], client=client)
            meta.update(status="bereit", vorschlag=v)
        except Exception as e:
            meta.update(status="fehler", fehler=str(e),
                        vorschlag={"fach": fach or "", "thema": "", "thema_neu": True, "art": "arbeitsblatt",
                                   "titel": Path(meta["name"]).stem.replace("_", " "), "begruendung": ""})
        if _meta(item_id):  # nicht inzwischen verworfen/abgelegt
            _write(meta)


def listing() -> list[dict]:
    from sqlalchemy import select
    from . import db
    t = db.eingang
    with db.engine().connect() as c:
        rows = [{k: r[k] for k in _COLS} for r in
                c.execute(select(t).where(t.c.ablage_id == L.ablage()).order_by(t.c.erstellt, t.c.id)).mappings()]
    out = []
    for m in rows:
        if not (_dir() / m["id"] / "inhalt" / m["datei"]).exists():  # Datei weg → Eintrag aufräumen
            _delete(m["id"])
            continue
        if m.get("vorschlag"):
            try:
                m["ziel"] = vorschau(m["id"], m["vorschlag"])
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
    _delete(item_id)
    shutil.rmtree(_dir() / item_id, ignore_errors=True)


def commit(item_id: str, wahl: dict, ausfuellen: bool, worker) -> dict:
    """Ablegen wie gewählt; optional direkt ausfüllen lassen (nur Arbeitsblätter)."""
    p = path_of(item_id)
    for k in ("fach", "thema", "titel"):
        if not str(wahl.get(k, "")).strip():
            raise ValueError(f"{k.capitalize()} fehlt")
    new = ablegen(p, wahl, log=lambda m: None)
    _delete(item_id)
    shutil.rmtree(_dir() / item_id, ignore_errors=True)
    state = L.State()
    out = {"rel": L.rel(new)}
    if ausfuellen and wahl["art"] == "arbeitsblatt" and new.is_file() and new.suffix.lower() in C.FILLABLE | C.CONVERTIBLE:
        out["job"] = worker.submit(new, force=True).to_dict()
    else:
        state.set(L.rel(new), "einsortiert", "über das Drop-Fenster abgelegt", art=wahl["art"])
    return out
