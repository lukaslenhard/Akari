"""Drop-Fenster: hochgeladene Dateien warten in .akari/neu/<id>/, bis die Person den Vorschlag
(Fach, Thema, Art, Titel) bestätigt oder geändert hat – dann ablegen und ggf. ausfüllen."""
from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

from . import config as C
from . import library as L
from .organize import ablegen, vorschlagen, vorschlagen_gruppe, ziel

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="akari-vorschlag")
_lock = threading.RLock()

# Ordner mit diesen Dateien sind Software-Projekte und bleiben beim Entpacken zusammen
PROJECT_FILES = {"package.json", "pom.xml", "build.gradle", "build.gradle.kts", "cmakelists.txt", "makefile", "cargo.toml",
                 "pyproject.toml", "setup.py", "go.mod", "composer.json", "gemfile", ".git"}
PROJECT_SUFFIXES = {".sln", ".csproj", ".vcxproj", ".xcodeproj", ".iml"}
JUNK = {"thumbs.db", "desktop.ini"}
GROUP_MAX = 20    # Dateien pro Claude-Anfrage
GROUP_DEPTH = 2   # ZIP-Ordner bis zu dieser Tiefe (≈ Fach/Thema) gemeinsam einordnen

_auto_log: dict[str, list[dict]] = {}  # Ablage → automatisch einsortierte Dateien (für die Oberfläche)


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


def _new_item() -> Path:
    item_id = secrets.token_hex(6)
    d = _dir() / item_id
    (d / "inhalt").mkdir(parents=True)
    return d


def _register(d: Path, path: Path, vorschlag_fn=None, **extra) -> dict:
    meta = {"id": d.name, "name": path.name, "datei": path.name, "ordner": path.is_dir(),
            "status": "analysiert", "vorschlag": None, "fehler": None, "erstellt": time.strftime("%H:%M:%S"),
            "viewable": path.is_file() and path.suffix.lower() in L.VIEWABLE,
            "fillable": path.is_file() and path.suffix.lower() in C.FILLABLE | C.CONVERTIBLE} | extra
    _write(d, meta)
    if vorschlag_fn:
        vorschlag_fn(d)
    return meta


def _is_project(d: Path) -> bool:
    return any(e.name.lower() in PROJECT_FILES or e.suffix.lower() in PROJECT_SUFFIXES for e in d.iterdir())


def _zip_units(out: Path) -> list[Path]:
    """Was aus einem ZIP einzeln eingeordnet wird: jede Datei – außer Software-Projekte, die bleiben als Ordner zusammen."""
    if _is_project(out):
        return [out]
    units: list[Path] = []

    def walk(d: Path):
        for e in sorted(d.iterdir(), key=lambda x: x.name.lower()):
            if e.name.startswith(".") or e.name.lower() in JUNK:
                continue
            if e.is_dir():
                if _is_project(e):
                    units.append(e)
                else:
                    walk(e)
            else:
                units.append(e)
    walk(out)
    return units


def add(filename: str, stream: BinaryIO, fach: str | None = None, vorschlag_client=None, auto: bool = False) -> list[dict]:
    """Datei speichern; ZIPs werden entpackt (jede Datei bzw. ein Software-Bündel ein Eintrag)."""
    name = Path(filename or "datei").name
    if not name or name.startswith("."):
        raise ValueError("ungültiger Dateiname")
    d = _new_item()
    try:
        return _add(d, name, stream, fach, vorschlag_client, auto)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)  # bei jedem Fehler nichts halb Hochgeladenes liegen lassen
        raise


def _add(d: Path, name: str, stream: BinaryIO, fach: str | None, vorschlag_client, auto: bool) -> list[dict]:
    dest = d / "inhalt" / name
    size, limit = 0, C.MAX_UPLOAD_MB * 1024 * 1024
    with open(dest, "wb") as fh:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                raise ValueError(f"{name} ist zu groß (max. {C.mb_text(C.MAX_UPLOAD_MB)})")
            fh.write(chunk)
    root = L.root()

    def start(item_dir: Path):
        _pool.submit(_suggest, root, item_dir, fach, vorschlag_client)

    if dest.suffix.lower() not in C.ARCHIVES:
        return [_register(d, dest, start, auto=auto)]
    # ZIP: entpacken; jede Datei einzeln einordnen, Ordner für Ordner vorschlagen lassen
    try:
        out = L.extract_zip(dest, d / "entpackt")
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as e:
        raise ValueError(f"{name}: ZIP-Archiv ist beschädigt oder nutzt ein nicht unterstütztes Format") from e
    except RuntimeError as e:  # zipfile meldet verschlüsselte Einträge als RuntimeError
        raise ValueError(f"{name}: ZIP-Archiv ist verschlüsselt (Passwort) oder beschädigt") from e
    units = _zip_units(out)
    if units == [out]:  # ganzes ZIP ist ein Software-Projekt
        nd = _new_item()
        target = nd / "inhalt" / Path(name).stem
        shutil.move(str(out), target)
        item = _register(nd, target, start, auto=auto)
        shutil.rmtree(d, ignore_errors=True)
        return [item]
    items, groups = [], {}
    for src in units:
        rel = src.relative_to(out)
        ordner = "/".join(rel.parent.parts[:GROUP_DEPTH])  # tiefere Unterordner zählen zum selben Thema
        nd = _new_item()
        target = nd / "inhalt" / src.name
        shutil.move(str(src), target)
        items.append(_register(nd, target, auto=auto, herkunft=rel.as_posix()))
        groups.setdefault(ordner, []).append(nd)
    shutil.rmtree(d, ignore_errors=True)
    _pool.submit(_suggest_zip, root, list(groups.items()), fach, vorschlag_client)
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
              fach: str | None = None, vorschlag_client=None, auto: bool = False) -> list[dict] | None:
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
            return add(name, fh, fach=fach, vorschlag_client=vorschlag_client, auto=auto)
    finally:
        part.unlink(missing_ok=True)


def _fallback(meta: dict, fach: str | None) -> dict:
    return {"fach": fach or "", "thema": "", "thema_neu": True, "art": "arbeitsblatt",
            "titel": Path(meta["name"]).stem.replace("_", " "), "begruendung": ""}


def _apply(root: Path, d: Path, meta: dict, v: dict | None, fach: str | None, fehler: str | None = None):
    """Vorschlag speichern; bei automatischem Einsortieren direkt ablegen."""
    if not (d / "meta.json").exists():  # inzwischen verworfen
        return
    if v and meta.get("auto"):
        # Ablegen und Protokoll zusammen, damit die Oberfläche nie einen Zwischenstand sieht
        with _lock:
            try:
                res = commit(d.name, v, ausfuellen=False, worker=None)
                _auto_log.setdefault(str(root), []).append({"name": meta["name"], "rel": res["rel"]})
                return
            except Exception as e:
                fehler = f"Automatisch einsortieren fehlgeschlagen: {e}"
        meta.update(status="fehler", fehler=fehler, vorschlag=v)
    elif v:
        meta.update(status="bereit", vorschlag=v, fehler=None)
    else:
        meta.update(status="fehler", fehler=fehler or "Claude hat keinen Vorschlag geliefert", vorschlag=_fallback(meta, fach))
    _write(d, meta)


def _suggest(root: Path, d: Path, fach: str | None, client):
    with L.use_root(root):
        meta = _meta(d)
        p = d / "inhalt" / meta["datei"]
        try:
            v, err = vorschlagen(p, log=lambda m: None, fach_fest=fach or None, name=meta["name"], client=client), None
        except Exception as e:
            v, err = None, str(e)
        _apply(root, d, meta, v, fach, err)


def _suggest_zip(root: Path, groups: list[tuple[str, list[Path]]], fach: str | None, client):
    """Ordner für Ordner; frühere Entscheidungen gehen als Kontext mit, damit Fächer und Themen einheitlich bleiben."""
    with L.use_root(root):
        bisher: list[str] = []
        for ordner, dirs in groups:
            for k in range(0, len(dirs), GROUP_MAX):
                chunk = [d for d in dirs[k:k + GROUP_MAX] if (d / "meta.json").exists()]
                if not chunk:
                    continue
                metas = [_meta(d) for d in chunk]
                # Anzeigename mit Unterordnern unterhalb der Gruppe (z. B. „DQL/SQL5_Group By/Aufgaben.pdf“)
                files = [(d / "inhalt" / m["datei"], m.get("herkunft", m["name"]).removeprefix(ordner).lstrip("/"))
                         for d, m in zip(chunk, metas)]
                try:
                    vs, err = vorschlagen_gruppe(files, ordner, bisher, fach_fest=fach, log=lambda m: None, client=client), None
                except Exception as e:
                    vs, err = [None] * len(chunk), str(e)
                for d, m, v in zip(chunk, metas, vs):
                    _apply(root, d, m, v, fach, err)
                for v in {(v["fach"], v["thema"]) for v in vs if v}:
                    bisher.append(f"Ordner „{ordner or '(oberste Ebene)'}“ → Fach „{v[0]}“, Thema „{v[1]}“")


def auto_log() -> list[dict]:
    """Seit dem letzten Abruf automatisch einsortierte Dateien dieser Ablage (und vergessen)."""
    with _lock:
        return _auto_log.pop(str(L.root()), [])


def listing() -> list[dict]:
    with _lock:  # nicht mitten in ein automatisches Ablegen hinein lesen
        return _listing()


def _listing() -> list[dict]:
    if not _dir().is_dir():
        return []
    entries = []
    for d in _dir().iterdir():
        try:  # ein Eintrag kann zwischendurch abgelegt (gelöscht) werden
            entries.append((d.stat().st_mtime, d, _meta(d)))
        except (FileNotFoundError, NotADirectoryError):
            continue
    out = []
    for _, d, m in sorted(entries, key=lambda e: e[0]):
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
