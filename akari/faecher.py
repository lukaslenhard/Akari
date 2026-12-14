"""Fächerliste pro Ablage (.akari/faecher.json): feste Liste, die man selbst bearbeitet.

Ein Fach ist ein Ordner oberster Ebene; `name` ist der Ordnername (kurz, z. B. „LF9“), `titel` der volle Name
(„Netzwerke“), `farbe` eine Akzentfarbe. Sobald die Liste Einträge hat, ordnet Claude nur noch in diese Fächer ein.
Ordner, die es schon gibt, aber noch nicht in der Liste stehen, werden beim Lesen angehängt.
"""
from __future__ import annotations

import re
import shutil
import threading
from pathlib import Path

from . import config as C
from . import library as L
from .jsonio import read_json, write_json
from .naming import EINGANG, clean, nfc

_lock = threading.RLock()
FARBE = re.compile(r"#[0-9a-fA-F]{6}")


def _file() -> Path:
    return L.state_dir() / "faecher.json"


def _save(entries: list[dict]):
    write_json(_file(), {"liste": entries}, private=False)


def liste() -> list[dict]:
    """Fächer in der eingestellten Reihenfolge – vorhandene Ordner sind immer dabei."""
    with _lock:
        raw = read_json(_file()).get("liste", [])
        entries = [{"name": e["name"], "titel": e.get("titel", ""), "farbe": e.get("farbe", "")}
                   for e in raw if isinstance(e, dict) and e.get("name")]
        ordner = {f.name for f in L.faecher()}
        known = {e["name"] for e in entries}
        changed = False
        for name in sorted(ordner - known, key=lambda n: nfc(n).lower()):
            entries.append({"name": name, "titel": "", "farbe": ""})
            changed = True
        for e in list(entries):  # Ordner von Hand gelöscht oder ausgenommen → Eintrag weg
            if e["name"] not in ordner:
                entries.remove(e)
                changed = True
        if changed and (entries or _file().exists()):
            _save(entries)
        return entries


def namen() -> list[str]:
    return [e["name"] for e in liste()]


def get(name: str) -> dict | None:
    return next((e for e in liste() if e["name"] == name), None)


def label(name: str) -> str:
    """„LF9 – Netzwerke“ für Claude und Anzeigen, sonst nur der Name."""
    e = get(name)
    shown = name.replace("_", " ")
    return f"{shown} – {e['titel']}" if e and e["titel"] else shown


def _check_name(name: str) -> str:
    n = clean(name, 40)
    if not n or n in L.ausgenommen() or n in (EINGANG, C.ORIGINALE) or n.startswith("."):
        raise ValueError(f"„{name}“ kann kein Fach sein")
    return n


def _check_farbe(farbe: str) -> str:
    farbe = (farbe or "").strip()
    if farbe and not FARBE.fullmatch(farbe):
        raise ValueError("Farbe bitte als #rrggbb")
    return farbe


def anlegen(name: str, titel: str = "", farbe: str = "") -> dict:
    with _lock:
        n = _check_name(name)
        if any(nfc(e["name"]).casefold() == nfc(n).casefold() for e in liste()):
            raise ValueError(f"Das Fach „{n}“ gibt es schon")
        (L.root() / n).mkdir(parents=True)
        entries = liste()
        if not any(e["name"] == n for e in entries):  # liste() hängt den neuen Ordner ggf. schon an
            entries.append({"name": n, "titel": "", "farbe": ""})
        for e in entries:
            if e["name"] == n:
                e.update(titel=titel.strip()[:80], farbe=_check_farbe(farbe))
        _save(entries)
        return next(e for e in entries if e["name"] == n)


def aendern(name: str, neu: str | None = None, titel: str | None = None, farbe: str | None = None,
            busy: set[str] = frozenset()) -> dict:
    """Voller Name/Farbe ändern; ein neuer Kurzname benennt den Ordner um (mit Status, Noten und Aufgaben)."""
    with _lock:
        entries = liste()
        e = next((x for x in entries if x["name"] == name), None)
        if e is None:
            raise KeyError(name)
        if neu is not None and neu.strip() and clean(neu, 40) != name:
            n = _check_name(neu)
            if any(x is not e and nfc(x["name"]).casefold() == nfc(n).casefold() for x in entries):
                raise ValueError(f"Das Fach „{n}“ gibt es schon")
            if any(r == name or r.startswith(name + "/") for r in busy):
                raise ValueError("In diesem Fach läuft gerade ein Auftrag – bitte warten")
            _rename(name, n)
            e["name"] = n
        if titel is not None:
            e["titel"] = titel.strip()[:80]
        if farbe is not None:
            e["farbe"] = _check_farbe(farbe)
        _save(entries)
        return dict(e)


def _rename(old: str, new: str):
    src, dst = L.root() / old, L.root() / new
    if dst.exists() and not (dst.resolve() == src.resolve()):  # nur Groß-/Kleinschreibung geändert ist erlaubt
        raise ValueError(f"Es gibt schon einen Ordner „{new}“")
    tmp = src.with_name(f".{src.name}.umbenennen")
    src.rename(tmp)
    tmp.rename(dst)
    L.State().rename(old, new)
    specs = L.state_dir() / "specs"
    if specs.is_dir():  # Ausfüll-Protokolle hängen am Pfad (a/b → a__b.json)
        for sp in specs.glob(old.replace("/", "__") + "__*.json"):
            sp.rename(specs / (new + sp.name[len(old):]))
    from . import aufgaben, noten
    noten.fach_umbenannt(old, new)
    aufgaben.fach_umbenannt(old, new)


def reihenfolge(names: list[str]):
    with _lock:
        entries = liste()
        pos = {n: i for i, n in enumerate(names)}
        entries.sort(key=lambda e: pos.get(e["name"], len(pos)))
        _save(entries)


def dateien(name: str) -> int:
    d = L.root() / name
    return sum(1 for f in d.rglob("*") if f.is_file() and not any(p.startswith(".") for p in f.relative_to(d).parts))


def entfernen(name: str):
    """Nur leere Fächer – sonst vorher neu einordnen lassen (die Dateien wandern in andere Fächer)."""
    with _lock:
        if get(name) is None:
            raise KeyError(name)
        n = dateien(name)
        if n:
            raise ValueError(f"Im Fach liegen noch {n} Datei(en) – erst neu einordnen lassen")
        shutil.rmtree(L.root() / name)
        _save([e for e in liste() if e["name"] != name])


def annotate(tree: list[dict]) -> list[dict]:
    """Übersicht in der Reihenfolge der Liste, mit vollem Namen und Farbe."""
    entries = {e["name"]: (i, e) for i, e in enumerate(liste())}
    for f in tree:
        e = entries.get(f["name"], (len(entries), {}))[1]
        f["titel"], f["farbe"] = e.get("titel", ""), e.get("farbe", "")
    tree.sort(key=lambda f: entries.get(f["name"], (len(entries),))[0])
    return tree
