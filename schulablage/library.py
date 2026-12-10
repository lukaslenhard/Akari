"""Ordnerstruktur <n>. Lehrjahr/<Fach>/<Thema>/…, Statusverwaltung, Originale-Ablage, ZIP/Office-Import."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import zipfile
from pathlib import Path

from . import config as C

_LJ = re.compile(r"^\d+\. Lehrjahr$")
_lock = threading.RLock()


# ---------------------------------------------------------------- Pfade

def root() -> Path:
    return C.ROOT


def rel(p: Path | None) -> str | None:
    return None if p is None else p.resolve().relative_to(root()).as_posix()


def safe_path(relpath: str) -> Path:
    """Relativen Pfad aus Web/CLI sicher auflösen – nie außerhalb des Berufsschulordners."""
    p = (root() / relpath).resolve()
    if p != root() and root() not in p.parents:
        raise ValueError(f"Pfad außerhalb der Ablage: {relpath}")
    return p


def is_filled(p: Path) -> bool:
    return "_ausgef" in unicodedata.normalize("NFC", p.stem)


def is_hidden_or_original(p: Path) -> bool:
    parts = p.resolve().relative_to(root()).parts
    return any(x.startswith(".") or x == C.ORIGINALE for x in parts)


def fach_dir(p: Path) -> Path:
    """<Lehrjahr>/<Fach> zu einer Datei; liegt sie höher, dient ihr Ordner als 'Fach'."""
    parts = p.resolve().relative_to(root()).parts
    if len(parts) >= 3:
        return root() / parts[0] / parts[1]
    return p.resolve().parent


def filled_name(p: Path) -> Path:
    return p.with_name(p.stem + C.FILLED_MARK + ".pdf")


def has_filled_sibling(p: Path) -> bool:
    stem = unicodedata.normalize("NFC", p.stem)
    for q in p.parent.glob("*_ausgef*.pdf"):
        if unicodedata.normalize("NFC", q.stem).split("_ausgef")[0] == stem:
            return True
    return False


def unique(dest: Path) -> Path:
    if not dest.exists():
        return dest
    for i in range(2, 1000):
        cand = dest.with_name(f"{dest.stem} ({i}){dest.suffix}")
        if not cand.exists():
            return cand
    raise RuntimeError(f"kein freier Name für {dest}")


def move_to_originale(p: Path) -> Path:
    fach = fach_dir(p)
    sub = p.resolve().parent.relative_to(fach)
    dest = unique(fach / C.ORIGINALE / sub / p.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), dest)
    return dest


def lehrjahre() -> list[Path]:
    return sorted(d for d in root().iterdir() if d.is_dir() and _LJ.match(d.name))


def faecher(lj: Path) -> list[Path]:
    return sorted(d for d in lj.iterdir() if d.is_dir() and not d.name.startswith("."))


# ---------------------------------------------------------------- Status

class State:
    """Merkt sich pro Datei (relativer Pfad) den Bearbeitungsstand: .schulablage/state.json"""

    _inst: "State | None" = None

    def __new__(cls):
        # ein gemeinsamer Stand pro Prozess (Web-Thread, Worker und Watcher teilen ihn)
        path = root() / C.STATE_DIRNAME / "state.json"
        with _lock:
            if cls._inst is None or cls._inst.path != path:
                inst = super().__new__(cls)
                inst.path = path
                inst.data = {"files": {}}
                if path.exists():
                    inst.data = json.loads(path.read_text(encoding="utf-8"))
                cls._inst = inst
            return cls._inst

    @property
    def initialized(self) -> bool:
        return self.path.exists()

    def get(self, relpath: str) -> dict | None:
        return self.data["files"].get(relpath)

    def set(self, relpath: str, status: str, note: str = "", **extra):
        with _lock:
            self.data["files"][relpath] = {"status": status, "note": note, "ts": time.strftime("%Y-%m-%d %H:%M"), **extra}
            self.save()

    def save(self):
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)


def candidates() -> list[Path]:
    """Alle unausgefüllten Arbeitsdateien in den Themenordnern (ohne Originale/versteckte Ordner)."""
    out = []
    for lj in lehrjahre():
        for p in sorted(lj.rglob("*")):
            if not p.is_file() or is_hidden_or_original(p) or is_filled(p):
                continue
            suf = p.suffix.lower()
            if suf in C.FILLABLE | C.CONVERTIBLE | C.ARCHIVES and not has_filled_sibling(p):
                out.append(p)
    return out


def baseline(state: State) -> int:
    """Erster Start: vorhandene Dateien als 'bestand' merken, damit nur NEUE automatisch ausgefüllt werden."""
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

def tree(state: State, busy: set[str] = frozenset()) -> list[dict]:
    out = []
    for lj in lehrjahre():
        lj_entry = {"name": lj.name, "faecher": []}
        for fach in faecher(lj):
            docs, others = [], []
            for p in sorted(fach.rglob("*")):
                if not p.is_file() or is_hidden_or_original(p):
                    continue
                sub = p.parent.relative_to(fach).as_posix()
                sub = "" if sub == "." else sub
                if is_filled(p):
                    stem = unicodedata.normalize("NFC", p.stem).split("_ausgef")[0]
                    orig = None
                    odir = fach / C.ORIGINALE / sub
                    if odir.is_dir():
                        hits = [q for q in odir.iterdir() if q.is_file() and unicodedata.normalize("NFC", q.stem) == stem]
                        hits.sort(key=lambda q: q.suffix.lower() != ".pdf")
                        orig = hits[0] if hits else None
                    st = state.get(rel(p)) or {}
                    docs.append({"name": stem, "ordner": sub, "filled": rel(p), "original": rel(orig), "status": "ausgefuellt",
                                 "note": st.get("note", ""), "kosten": st.get("kosten", ""),
                                 "busy": bool(orig) and rel(orig) in busy})
                elif p.suffix.lower() in C.FILLABLE | C.CONVERTIBLE | C.ARCHIVES and not has_filled_sibling(p):
                    r = rel(p)
                    st = state.get(r) or {}
                    status = "in_arbeit" if r in busy else st.get("status", "neu")
                    docs.append({"name": p.stem, "ordner": sub, "filled": None, "original": r,
                                 "status": status, "note": st.get("note", ""), "typ": p.suffix.lower()[1:]})
                else:
                    others.append({"name": p.name, "ordner": sub, "rel": rel(p)})
            docs.sort(key=lambda d: (d["ordner"], d["name"].lower()))
            lj_entry["faecher"].append({"name": fach.name, "rel": rel(fach), "docs": docs, "dateien": others})
        out.append(lj_entry)
    return out


# ---------------------------------------------------------------- Import

def extract_zip(zp: Path) -> list[Path]:
    """ZIP sicher in einen gleichnamigen neuen Ordner entpacken (kein Pfad-Ausbruch). Die ZIP bleibt liegen."""
    dest = unique(zp.with_suffix(""))
    out = []
    with zipfile.ZipFile(zp) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.flag_bits & 0x800 == 0:  # nicht als UTF-8 markiert → cp437 rückgängig machen
                try:
                    name = name.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            name = unicodedata.normalize("NFC", name)
            if info.is_dir() or name.startswith("__MACOSX/") or Path(name).name.startswith("."):
                continue
            target = (dest / name).resolve()
            if dest.resolve() not in target.parents:
                continue  # ../ oder absoluter Pfad → ignorieren
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            out.append(target)
    return out


def convert_to_pdf(p: Path) -> Path:
    """Office-Datei per LibreOffice in ein temporäres PDF umwandeln."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) nicht installiert – Office-Dateien können nicht umgewandelt werden")
    outdir = Path(tempfile.mkdtemp(prefix="schulablage-"))
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(outdir), str(p)],
                   check=True, capture_output=True, timeout=180)
    pdf = outdir / (p.stem + ".pdf")
    if not pdf.exists():
        raise RuntimeError(f"Umwandlung fehlgeschlagen: {p.name}")
    return pdf
