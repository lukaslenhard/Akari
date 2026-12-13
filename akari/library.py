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
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import config as C
from .jsonio import read_json, write_json
from .naming import ARTEN, EINGANG, display, is_topic, nfc, number_of

_lock = threading.RLock()
_ROOT: contextvars.ContextVar[Path | None] = contextvars.ContextVar("akari_root", default=None)

DOC_LIKE = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".ppt", ".pptx", ".odp", ".odg", ".xls", ".xlsx", ".ods", ".csv",
            ".txt", ".md", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".zip"}
IMAGES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
VIEWABLE = {".pdf"} | IMAGES | C.CONVERTIBLE | {".odg", ".ppt", ".xls", ".xlsx", ".ods"}
TEXTLIKE = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md"}
SOFFICE_TIMEOUT = 180
_FILLED = re.compile(re.escape(C.FILLED_MARK) + r"(?: \(\d+\))?$")  # auch „… (2)“ von unique()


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
    return bool(_FILLED.search(nfc(p.stem)))


def base_stem(p: Path) -> str:
    return _FILLED.sub("", nfc(p.stem))


is_topic_name = is_topic  # Alias für ältere Aufrufer


def is_hidden(p: Path) -> bool:
    return any(x.startswith(".") for x in p.resolve().relative_to(root()).parts)


_ablage_cache: dict[Path, tuple[int, dict]] = {}


def ablage_settings() -> dict:
    """Einstellungen der Ablage (.akari/ablage.json) – zwischengespeichert, solange sich die Datei nicht ändert."""
    f = state_dir() / "ablage.json"
    try:
        mtime = f.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    hit = _ablage_cache.get(f)
    if hit is None or hit[0] != mtime:
        hit = _ablage_cache[f] = (mtime, read_json(f))
    return dict(hit[1])


def ausgenommen() -> set[str]:
    """Ordner auf oberster Ebene, die kein Fach sind und nie angefasst werden (z. B. 'Riedenburg')."""
    return set(ablage_settings().get("ausgenommen", []))


def set_ausgenommen(names: list[str]):
    f = state_dir() / "ablage.json"
    with _lock:
        write_json(f, ablage_settings() | {"ausgenommen": sorted(set(names))}, private=False)
        _ablage_cache.pop(f, None)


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
    for q in (d.glob(f"{glob_escape(orig.stem)}{C.FILLED_MARK}*.pdf") if d.is_dir() else []):
        if is_filled(q) and base_stem(q) == nfc(orig.stem):
            return q
    return d / name


def filled_name(p: Path) -> Path:
    return p.with_name(p.stem + C.FILLED_MARK + ".pdf")


def has_filled_sibling(p: Path) -> bool:
    stem = nfc(p.stem)
    return any(is_filled(q) and base_stem(q) == stem for q in p.parent.glob(f"*{C.FILLED_MARK}*.pdf"))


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


def prune_dirs(d: Path, keep: frozenset[str] = frozenset(), include_self: bool = False):
    """Ordner unter d (von unten nach oben) entfernen, die leer sind oder nur versteckte Dateien wie .directory
    enthalten. Ordnernamen in keep bleiben; versteckte Ordner (z. B. .git) werden nie angefasst."""
    if not d.is_dir():
        return
    dirs = sorted((x for x in d.rglob("*") if x.is_dir() and not x.is_symlink()
                   and not any(part.startswith(".") for part in x.relative_to(d).parts)), key=lambda x: -len(x.parts))
    for x in dirs + ([d] if include_self else []):
        if x.name not in keep and all(e.name.startswith(".") and e.is_file() and not e.is_symlink() for e in x.iterdir()):
            shutil.rmtree(x)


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
    """Pro Ablage: Bearbeitungsstand und Art jeder Datei (.akari/state.json) und Angaben zu Themen."""

    _insts: dict[Path, "State"] = {}

    def __new__(cls):
        # ein gemeinsamer Stand pro Ablage und Prozess (Web, Worker und Überwachung teilen ihn)
        path = state_dir() / "state.json"
        with _lock:
            inst = cls._insts.get(path)
            if inst is None:
                inst = super().__new__(cls)
                inst.path = path
                inst.data = {"files": {}, "themen": {}}
                if path.exists():
                    inst.data = json.loads(path.read_text(encoding="utf-8"))
                    inst.data.setdefault("themen", {})
                cls._insts[path] = inst
            return inst

    @classmethod
    def reset(cls):
        cls._insts.clear()

    @property
    def initialized(self) -> bool:
        return self.path.exists()

    def get(self, relpath: str) -> dict | None:
        return self.data["files"].get(relpath)

    def set(self, relpath: str, status: str, note: str = "", **extra):
        """Status setzen; eine schon bekannte Art bleibt erhalten, wenn keine neue angegeben ist."""
        with _lock:
            old = self.data["files"].get(relpath) or {}
            entry = {"status": status, "note": note, "ts": time.strftime("%Y-%m-%d %H:%M"), **extra}
            if "art" not in entry and old.get("art"):
                entry["art"] = old["art"]
            self.data["files"][relpath] = entry
            self.save()

    def set_art(self, relpath: str, art: str):
        if art not in ARTEN:
            raise ValueError(f"unbekannte Art: {art}")
        with _lock:
            e = self.data["files"].setdefault(relpath, {"status": "einsortiert", "note": "", "ts": time.strftime("%Y-%m-%d %H:%M")})
            e["art"] = art
            self.save()

    def thema(self, relpath: str) -> dict:
        return self.data["themen"].get(relpath, {})

    def set_thema(self, relpath: str, **values):
        with _lock:
            self.data["themen"].setdefault(relpath, {}).update(values)
            self.save()

    def files(self) -> dict[str, dict]:
        """Kopie aller Datei-Einträge (zum Durchgehen, während sich der Stand ändert)."""
        with _lock:
            return dict(self.data["files"])

    def set_many(self, entries: dict[str, dict]):
        """Gespeicherte Einträge unverändert zurückschreiben (z. B. aus dem Papierkorb)."""
        with _lock:
            self.data["files"].update(entries)
            self.save()

    def pop(self, relpath: str) -> dict | None:
        with _lock:
            v = self.data["files"].pop(relpath, None)
            self.save()
            return v

    def rename(self, old: str, new: str):
        """Einträge (auch alle darunter liegenden, falls Ordner) auf neuen Pfad umschreiben."""
        with _lock:
            for table in (self.data["files"], self.data["themen"]):
                for k in list(table):
                    if k == old or k.startswith(old + "/"):
                        table[new + k[len(old):]] = table.pop(k)
            self.save()

    def save(self):
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)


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
        if e.name.startswith(".") or e.name == C.ORIGINALE or e.is_symlink():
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
    n = 0
    for p in candidates():
        r = rel(p)
        if not state.get(r):
            state.data["files"][r] = {"status": "bestand", "note": "war beim Einrichten schon da", "ts": time.strftime("%Y-%m-%d %H:%M")}
            n += 1
    state.save()
    return n


def pending(state: State) -> list[Path]:
    return [p for p in candidates() if not state.get(rel(p))]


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
    out = []
    for fach in faecher():
        themen = [topic_entry(t, fach, state, busy) for t in topics(fach)]
        loose = topic_entry(None, fach, state, busy)
        if loose["dateien"]:
            themen.append(loose)
        out.append({"name": fach.name, "rel": rel(fach), "themen": themen})
    return out


# ---------------------------------------------------------------- Import

def extract_zip(zp: Path, dest: Path | None = None, max_mb: int | None = None) -> Path:
    """ZIP sicher entpacken (kein Pfad-Ausbruch, Größengrenze gegen ZIP-Bomben). Liefert den Zielordner."""
    max_mb = C.MAX_UNZIP_MB if max_mb is None else max_mb
    limit = max_mb * 1024 * 1024
    too_big = ValueError(f"{zp.name}: entpackt größer als {C.mb_text(max_mb)}")
    dest = unique(dest or zp.with_suffix(""))
    dest.mkdir(parents=True)
    try:
        with zipfile.ZipFile(zp) as zf:
            if sum(i.file_size for i in zf.infolist()) > limit:
                raise too_big
            _extract_members(zf, dest, limit, too_big)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    kids = list(dest.iterdir())
    if len(kids) == 1 and kids[0].is_dir():  # nur ein einzelner Ordner drin → eine Ebene hochziehen
        tmp = dest.with_name(dest.name + ".tmp")
        kids[0].rename(tmp)
        dest.rmdir()
        tmp.rename(dest)
    return dest


def _extract_members(zf: zipfile.ZipFile, dest: Path, limit: int, too_big: Exception):
    written = 0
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
            while chunk := src.read(1024 * 1024):  # echte Bytes zählen, Header-Angaben können lügen
                written += len(chunk)
                if written > limit:
                    raise too_big
                out.write(chunk)


def convert_to_pdf(p: Path, outdir: Path | None = None) -> Path:
    """Office-Datei per LibreOffice in ein PDF umwandeln."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) nicht installiert – Office-Dateien können nicht umgewandelt werden")
    own = outdir is None
    outdir = outdir or Path(tempfile.mkdtemp(prefix="akari-"))
    # eigenes LibreOffice-Profil pro Aufruf: sonst scheitern parallele Läufe (oder ein offenes LibreOffice) stillschweigend
    profile = Path(tempfile.mkdtemp(prefix="akari-lo-"))
    cmd = [soffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--convert-to", "pdf",
           "--outdir", str(outdir), str(p)]
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as proc:
            try:
                out, err = proc.communicate(timeout=SOFFICE_TIMEOUT)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):  # ganze Prozessgruppe, soffice startet Kindprozesse
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                raise
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, cmd, out, err)
        pdf = outdir / (p.stem + ".pdf")
        if not pdf.exists():
            raise RuntimeError(f"Umwandlung fehlgeschlagen: {p.name}")
        return pdf
    except BaseException:
        if own:
            shutil.rmtree(outdir, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(profile, ignore_errors=True)
