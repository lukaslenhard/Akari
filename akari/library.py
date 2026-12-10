"""Ablage-Struktur, Status, Originale, Kandidatensuche, Übersicht und Import (ZIP/Office).

Schema (siehe naming.py):
  <Fach>/NN_Thema/NN_Titel[_ausgefuellt].ext
  <Fach>/Originale/NN_Thema/NN_Titel.ext
  Eingang/                      ← beliebige neue Dateien, werden einsortiert

Jede angemeldete Person hat ihre eigene Ablage. Welche gerade gilt, steht in einer ContextVar
(`use_root`) – Web-Anfragen, Jobs und Überwachung setzen sie jeweils für ihre Person.
"""
from __future__ import annotations

import contextlib
import contextvars
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import config as C
from .naming import ARTEN, EINGANG, display, is_topic, nfc, number_of

_lock = threading.RLock()
_ROOT: contextvars.ContextVar[Path | None] = contextvars.ContextVar("akari_root", default=None)

DOC_LIKE = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".ppt", ".pptx", ".odp", ".odg", ".xls", ".xlsx", ".ods", ".csv",
            ".txt", ".md", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".zip"}
IMAGES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
VIEWABLE = {".pdf"} | IMAGES | C.CONVERTIBLE | {".odg", ".ppt", ".xls", ".xlsx", ".ods"}
TEXTLIKE = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md"}


# ---------------------------------------------------------------- Pfade

def root() -> Path:
    return _ROOT.get() or C.ROOT


@contextlib.contextmanager
def use_root(path: Path):
    tok = _ROOT.set(Path(path).resolve())
    try:
        yield
    finally:
        _ROOT.reset(tok)


def state_dir() -> Path:
    return root() / C.STATE_DIRNAME


def rel(p: Path | None) -> str | None:
    return None if p is None else p.resolve().relative_to(root()).as_posix()


def safe_path(relpath: str) -> Path:
    """Relativen Pfad aus Web/CLI sicher auflösen – nie außerhalb der eigenen Ablage."""
    p = (root() / relpath).resolve()
    if p != root() and root() not in p.parents:
        raise ValueError(f"Pfad außerhalb der Ablage: {relpath}")
    return p


def eingang() -> Path:
    return root() / EINGANG


def is_filled(p: Path) -> bool:
    return "_ausgef" in nfc(p.stem)


def base_stem(p: Path) -> str:
    return nfc(p.stem).split("_ausgef")[0]


def is_topic_name(name: str) -> bool:
    return is_topic(name)


def is_hidden(p: Path) -> bool:
    return any(x.startswith(".") for x in p.resolve().relative_to(root()).parts)


_aid_cache: dict[str, int] = {}
_settings_cache: dict[int, tuple[float, dict]] = {}


def ablage() -> int:
    """Datenbank-ID der aktuellen Ablage."""
    from . import db
    key = f"{db.url()}|{root()}"
    aid = _aid_cache.get(key)
    if aid is None:
        aid = _aid_cache[key] = db.ablage_id(root())
    return aid


def ablage_settings() -> dict:
    from . import db
    aid = ablage()
    hit = _settings_cache.get(aid)
    if hit and time.time() - hit[0] < 5:
        return hit[1]
    s = db.ablage_row(aid)["settings"] or {}
    _settings_cache[aid] = (time.time(), s)
    return s


def ausgenommen() -> set[str]:
    """Ordner auf oberster Ebene, die kein Fach sind und nie angefasst werden (z. B. 'Riedenburg')."""
    return set(ablage_settings().get("ausgenommen", []))


def set_ausgenommen(names: list[str]):
    from . import db
    s = dict(ablage_settings()) | {"ausgenommen": sorted(set(names))}
    db.update_ablage(ablage(), settings=s)
    _settings_cache.pop(ablage(), None)


@dataclass
class Loc:
    fach: Path | None = None
    originale: bool = False
    topic: str | None = None
    rest: tuple[str, ...] = field(default_factory=tuple)  # Unterordner zwischen Thema und Datei
    eingang: bool = False

    @property
    def sorted(self) -> bool:
        return bool(self.fach and self.topic and is_topic(self.topic) and not self.originale and not self.rest)


def location(p: Path) -> Loc:
    parts = p.resolve().relative_to(root()).parts
    if not parts:
        return Loc()
    if parts[0] == EINGANG:
        return Loc(eingang=True)
    if parts[0].startswith(".") or parts[0] in ausgenommen() or len(parts) < 2:
        return Loc()
    loc = Loc(fach=root() / parts[0])
    after = list(parts[1:])
    if after and after[0] == C.ORIGINALE:
        loc.originale = True
        after = after[1:]
    dirs = after[:-1]
    if dirs:
        loc.topic, loc.rest = dirs[0], tuple(dirs[1:])
    return loc


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-.]+", "", nfc(s).lower())


def originals_for(filled: Path) -> list[Path]:
    """Leere Originale zu einer ausgefüllten Datei (gleicher Name, alle Endungen; PDF zuerst)."""
    loc = location(filled)
    if not loc.fach:
        return []
    odir = loc.fach / C.ORIGINALE
    if loc.topic:
        odir = odir.joinpath(loc.topic, *loc.rest)
    return match_originals(odir, filled)


def match_originals(odir: Path, filled: Path) -> list[Path]:
    if not odir.is_dir():
        return []
    base = base_stem(filled)
    files = [q for q in odir.iterdir() if q.is_file()]
    hits = [q for q in files if nfc(q.stem) == base]
    if not hits:  # tolerant: 'LS01_X_im_Y' ↔ 'LS01_X im Y_Wo_Hz'
        nb = _norm(base)
        hits = [q for q in files if len(nb) >= 6 and (_norm(q.stem).startswith(nb) or nb.startswith(_norm(q.stem)))
                and len(_norm(q.stem)) >= 6]
    hits.sort(key=lambda q: (q.suffix.lower() != ".pdf", q.name))
    return hits


def glob_escape(s: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", s)


def filled_target(orig: Path) -> Path:
    """Wohin die ausgefüllte Version eines Originals aus Originale/ gehört."""
    loc = location(orig)
    name = orig.stem + C.FILLED_MARK + ".pdf"
    if not loc.fach:
        return orig.parent.parent / name
    d = loc.fach.joinpath(loc.topic, *loc.rest) if loc.topic else loc.fach
    for q in (d.glob(f"{glob_escape(orig.stem)}_ausgef*.pdf") if d.is_dir() else []):
        return q
    return d / name


def filled_name(p: Path) -> Path:
    return p.with_name(p.stem + C.FILLED_MARK + ".pdf")


def has_filled_sibling(p: Path) -> bool:
    stem = nfc(p.stem)
    return any(base_stem(q) == stem for q in p.parent.glob("*_ausgef*.pdf"))


def unique(dest: Path) -> Path:
    if not dest.exists():
        return dest
    for i in range(2, 1000):
        cand = dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        if not cand.exists():
            return cand
    raise RuntimeError(f"kein freier Name für {dest}")


def move(src: Path, dest: Path) -> Path:
    dest = unique(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), dest)
    return dest


def move_to_originale(p: Path) -> Path:
    loc = location(p)
    if not loc.fach:
        return move(p, p.parent / C.ORIGINALE / p.name)
    d = loc.fach / C.ORIGINALE
    if loc.topic:
        d = d.joinpath(loc.topic, *loc.rest)
    return move(p, d / p.name)


def remove_empty_dirs(start: Path):
    """Leere Ordner von start aufwärts entfernen (Fach, Originale und Eingang bleiben)."""
    d = start
    while d != root() and d.is_dir() and root() in d.parents and not any(d.iterdir()):
        parts = d.relative_to(root()).parts
        if len(parts) <= 1 or (len(parts) == 2 and parts[1] == C.ORIGINALE) or parts[0].startswith("."):
            break
        d.rmdir()
        d = d.parent


def faecher() -> list[Path]:
    if not root().is_dir():
        return []
    skip = ausgenommen() | {EINGANG}
    return sorted((d for d in root().iterdir() if d.is_dir() and not d.name.startswith(".") and d.name not in skip),
                  key=lambda d: nfc(d.name).lower())


def topics(fach: Path) -> list[Path]:
    return sorted((d for d in fach.iterdir() if d.is_dir() and not d.name.startswith(".") and d.name != C.ORIGINALE),
                  key=lambda d: nfc(d.name).lower())


# ---------------------------------------------------------------- Status

class State:
    """Bearbeitungsstand und Art jeder Datei sowie Angaben zu Themen – in der Datenbank (Tabellen dateien/themen).

    get()/thema() lesen direkt aus der Datenbank; preload() holt alles auf einmal (für Übersichten)."""

    def __init__(self):
        self.aid = ablage()
        self._files: dict[str, dict] | None = None
        self._themen: dict[str, dict] | None = None

    @classmethod
    def reset(cls):
        _aid_cache.clear()
        _settings_cache.clear()

    def preload(self) -> "State":
        from . import db
        from sqlalchemy import select
        with db.engine().connect() as c:
            self._files = {r["rel"]: db.file_entry(r) for r in
                           c.execute(select(db.dateien).where(db.dateien.c.ablage_id == self.aid)).mappings()}
            self._themen = {r["rel"]: _thema_entry(r) for r in
                            c.execute(select(db.themen).where(db.themen.c.ablage_id == self.aid)).mappings()}
        return self

    @property
    def initialized(self) -> bool:
        from . import db
        return bool(db.ablage_row(self.aid)["eingerichtet"])

    def mark_initialized(self):
        from . import db
        db.update_ablage(self.aid, eingerichtet=True)

    def files(self) -> dict[str, dict]:
        if self._files is None:
            self.preload()
        return dict(self._files)

    def get(self, relpath: str) -> dict | None:
        if self._files is not None:
            return self._files.get(relpath)
        from . import db
        from sqlalchemy import select
        t = db.dateien
        with db.engine().connect() as c:
            row = c.execute(select(t).where(t.c.ablage_id == self.aid, t.c.rel == relpath)).mappings().first()
        return db.file_entry(row) if row else None

    def _put(self, c, relpath: str, entry: dict):
        from . import db
        db.upsert(c, db.dateien, db.file_row(self.aid, relpath, entry), ["ablage_id", "rel"])
        if self._files is not None:
            self._files[relpath] = entry

    def set(self, relpath: str, status: str, note: str = "", **extra):
        """Status setzen; eine schon bekannte Art bleibt erhalten, wenn keine neue angegeben ist."""
        from . import db
        entry = {"status": status, "note": note, "ts": time.strftime("%Y-%m-%d %H:%M"), **extra}
        with _lock, db.engine().begin() as c:
            if "art" not in entry:
                old = self.get(relpath) or {}
                if old.get("art"):
                    entry["art"] = old["art"]
            self._put(c, relpath, entry)

    def set_many(self, entries: dict[str, dict]):
        from . import db
        if not entries:
            return
        with _lock, db.engine().begin() as c:
            rows = [db.file_row(self.aid, r, e) for r, e in entries.items()]
            for i in range(0, len(rows), 500):
                db.upsert(c, db.dateien, rows[i:i + 500], ["ablage_id", "rel"])
        if self._files is not None:
            self._files.update(entries)

    def set_art(self, relpath: str, art: str):
        from . import db
        if art not in ARTEN:
            raise ValueError(f"unbekannte Art: {art}")
        with _lock, db.engine().begin() as c:
            e = self.get(relpath) or {"status": "einsortiert", "note": "", "ts": time.strftime("%Y-%m-%d %H:%M")}
            self._put(c, relpath, {**e, "art": art})

    def thema(self, relpath: str) -> dict:
        if self._themen is not None:
            return self._themen.get(relpath, {})
        from . import db
        from sqlalchemy import select
        t = db.themen
        with db.engine().connect() as c:
            row = c.execute(select(t).where(t.c.ablage_id == self.aid, t.c.rel == relpath)).mappings().first()
        return _thema_entry(row) if row else {}

    def set_thema(self, relpath: str, **values):
        from . import db
        t = db.themen
        with _lock, db.engine().begin() as c:
            cur = self.thema(relpath) | values
            db.upsert(c, t, {"ablage_id": self.aid, "rel": relpath, "lehrjahr": cur.get("lehrjahr"),
                             "extra": {k: v for k, v in cur.items() if k != "lehrjahr"} or None}, ["ablage_id", "rel"])
        if self._themen is not None:
            self._themen[relpath] = cur

    def pop(self, relpath: str) -> dict | None:
        from . import db
        t = db.dateien
        with _lock, db.engine().begin() as c:
            v = self.get(relpath)
            c.execute(t.delete().where(t.c.ablage_id == self.aid, t.c.rel == relpath))
        if self._files is not None:
            self._files.pop(relpath, None)
        return v

    def rename(self, old: str, new: str):
        """Einträge (auch alle darunter liegenden, falls Ordner) auf neuen Pfad umschreiben."""
        from . import db
        from sqlalchemy import or_, select
        with _lock, db.engine().begin() as c:
            for t in (db.dateien, db.themen):
                hit = or_(t.c.rel == old, t.c.rel.startswith(old + "/", autoescape=True))
                rels = [r for (r,) in c.execute(select(t.c.rel).where(t.c.ablage_id == self.aid, hit))]
                targets = {r: new + r[len(old):] for r in rels}
                if not targets:
                    continue
                stale = [n for n in targets.values() if n not in targets]
                if stale:
                    c.execute(t.delete().where(t.c.ablage_id == self.aid, t.c.rel.in_(stale)))
                tmp = {r: f"//akari-tmp/{i}" for i, r in enumerate(rels)}      # zweistufig: keine Schlüssel-Kollisionen
                for r, x in tmp.items():
                    c.execute(t.update().where(t.c.ablage_id == self.aid, t.c.rel == r).values(rel=x))
                for r, x in tmp.items():
                    c.execute(t.update().where(t.c.ablage_id == self.aid, t.c.rel == x).values(rel=targets[r]))
        self._files = self._themen = None      # Zwischenspeicher verwerfen


def _thema_entry(row) -> dict:
    d = dict(row["extra"] or {})
    if row["lehrjahr"] is not None:
        d["lehrjahr"] = row["lehrjahr"]
    return d


def art_of(p: Path, state: State) -> str:
    """Art einer Datei: gespeichert, sonst geschätzt."""
    st = state.get(rel(p)) or {}
    if st.get("art") in ARTEN:
        return st["art"]
    if p.is_dir():
        return "material"
    if is_filled(p) or location(p).originale:
        return "arbeitsblatt"
    if st.get("status") == "kein_arbeitsblatt":
        return "skript"
    suf = p.suffix.lower()
    if suf in C.FILLABLE | C.CONVERTIBLE and suf not in {".pptx", ".odp"} and st.get("status") not in ("bestand", "einsortiert"):
        return "arbeitsblatt"
    return "skript" if suf in TEXTLIKE else "material"


# ---------------------------------------------------------------- Kandidaten (neu → einsortieren/ausfüllen)

def _only_docs(d: Path) -> bool:
    return all(f.suffix.lower() in DOC_LIKE for f in d.rglob("*") if f.is_file() and not f.name.startswith("."))


def _scan(d: Path, level: str, out: list[Path]):
    for e in sorted(d.iterdir(), key=lambda x: x.name):
        if e.name.startswith(".") or e.name == C.ORIGINALE:
            continue
        if e.is_file():
            if not is_filled(e) and not has_filled_sibling(e):
                out.append(e)
        elif e.is_dir():
            if level == "fach" and is_topic(e.name):
                _scan(e, "thema", out)
            elif level == "thema" or not _only_docs(e):
                out.append(e)  # Ordner im Thema bzw. Bündel (Software/Code) – als Ganzes
            else:
                _scan(e, "lose", out)


def candidates() -> list[Path]:
    out: list[Path] = []
    for f in faecher():
        _scan(f, "fach", out)
    if eingang().is_dir():
        _scan(eingang(), "lose", out)
    return out


def baseline(state: State) -> int:
    """Erster Start: vorhandene Dateien als 'bestand' merken, damit nur NEUE automatisch bearbeitet werden."""
    known = state.files()
    neu = {}
    for p in candidates():
        r = rel(p)
        if r not in known:
            neu[r] = {"status": "bestand", "note": "war beim Einrichten schon da", "ts": time.strftime("%Y-%m-%d %H:%M")}
    state.set_many(neu)
    state.mark_initialized()
    eingang().mkdir(parents=True, exist_ok=True)
    return len(neu)


def pending(state: State) -> list[Path]:
    known = State().files()
    return [p for p in candidates() if rel(p) not in known]


# ---------------------------------------------------------------- Übersicht

def _entry(p: Path, state: State, busy: set[str]) -> dict:
    r = rel(p)
    st = state.get(r) or {}
    is_dir = p.is_dir()
    return {"name": display(p.name if is_dir else p.stem), "nr": number_of(p.name), "rel": r, "art": art_of(p, state),
            "typ": "ordner" if is_dir else p.suffix.lower().lstrip("."), "filled": None, "original": None,
            "status": "in_arbeit" if r in busy else st.get("status", "neu"), "note": st.get("note", ""),
            "kosten": st.get("kosten", ""), "zusammenfassung": bool(st.get("zusammenfassung")), "anzahl": sum(1 for f in p.rglob("*") if f.is_file()) if is_dir else None,
            "viewable": (not is_dir) and p.suffix.lower() in VIEWABLE,
            "fillable": (not is_dir) and p.suffix.lower() in C.FILLABLE | C.CONVERTIBLE}


def topic_entry(t: Path | None, fach: Path, state: State, busy: set[str]) -> dict:
    """Ein Themenordner mit allen Dateien. t=None → lose Dateien direkt im Fach."""
    files, paired = [], set()
    entries = [e for e in (sorted(t.iterdir()) if t else sorted(fach.iterdir()))
               if not e.name.startswith(".") and e.name != C.ORIGINALE and (t is not None or e.is_file())]
    for e in entries:
        if e.is_file() and is_filled(e):
            origs = originals_for(e)
            paired.update(origs)
            d = _entry(e, state, busy)
            o = origs[0] if origs else None
            d.update(name=display(base_stem(e)), art="arbeitsblatt", filled=rel(e), original=rel(o),
                     status="in_arbeit" if o and rel(o) in busy else "ausgefuellt")
            files.append(d)
        elif e.is_file() and has_filled_sibling(e):
            continue
        else:
            d = _entry(e, state, busy)
            if d["art"] == "arbeitsblatt" and d["fillable"]:
                d["original"] = d["rel"]
            files.append(d)
    odir = fach / C.ORIGINALE / t.name if t else None
    if odir and odir.is_dir():  # Originale ohne ausgefüllte Version
        for o in sorted(odir.rglob("*")):
            if o.is_file() and o not in paired and o.suffix.lower() in C.FILLABLE | C.CONVERTIBLE:
                d = _entry(o, state, busy)
                d.update(art="arbeitsblatt", original=d["rel"],
                         status=d["status"] if d["status"] not in ("neu",) else "nur_original")
                files.append(d)
    files.sort(key=lambda d: (d["nr"] is None, d["nr"] or 0, d["name"].lower()))
    meta = state.thema(rel(t)) if t else {}
    return {"name": t.name if t else "", "titel": display(t.name) if t else "Nicht einsortiert",
            "nr": number_of(t.name) if t else None, "rel": rel(t) if t else rel(fach),
            "sortiert": bool(t and is_topic(t.name)), "lehrjahr": meta.get("lehrjahr"), "dateien": files}


def tree(state: State, busy: set[str] = frozenset()) -> list[dict]:
    state = State().preload()
    out = []
    for fach in faecher():
        themen = [topic_entry(t, fach, state, busy) for t in topics(fach)]
        loose = topic_entry(None, fach, state, busy)
        if loose["dateien"]:
            themen.append(loose)
        out.append({"name": fach.name, "rel": rel(fach), "themen": themen})
    return out


# ---------------------------------------------------------------- Import

def extract_zip(zp: Path, dest: Path | None = None) -> Path:
    """ZIP sicher entpacken (kein Pfad-Ausbruch). Liefert den Zielordner."""
    dest = unique(dest or zp.with_suffix(""))
    dest.mkdir(parents=True)
    with zipfile.ZipFile(zp) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.flag_bits & 0x800 == 0:  # nicht als UTF-8 markiert → cp437 rückgängig machen
                try:
                    name = name.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            name = nfc(name)
            if info.is_dir() or name.startswith("__MACOSX/") or Path(name).name.startswith("."):
                continue
            target = (dest / name).resolve()
            if dest.resolve() not in target.parents:
                continue  # ../ oder absoluter Pfad → ignorieren
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    kids = list(dest.iterdir())
    if len(kids) == 1 and kids[0].is_dir():  # nur ein einzelner Ordner drin → eine Ebene hochziehen
        tmp = dest.with_name(dest.name + ".tmp")
        kids[0].rename(tmp)
        dest.rmdir()
        tmp.rename(dest)
    return dest


def convert_to_pdf(p: Path, outdir: Path | None = None) -> Path:
    """Office-Datei per LibreOffice in ein PDF umwandeln."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) nicht installiert – Office-Dateien können nicht umgewandelt werden")
    outdir = outdir or Path(tempfile.mkdtemp(prefix="akari-"))
    outdir.mkdir(parents=True, exist_ok=True)
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(outdir), str(p)],
                   check=True, capture_output=True, timeout=180)
    pdf = outdir / (p.stem + ".pdf")
    if not pdf.exists():
        raise RuntimeError(f"Umwandlung fehlgeschlagen: {p.name}")
    return pdf
