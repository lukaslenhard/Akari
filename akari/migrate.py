"""Einmalige Umstellung der alten Ablage (Schulablage) auf das Akari-Schema.

alt:  <n>. Lehrjahr/<Fach>/NN_Thema/{Arbeitsblätter,Skripte,Material}/NN_Titel…
      <n>. Lehrjahr/<Fach>/Originale/NN_Thema/…
neu:  <Fach>/NN_Thema/NN_Titel…          (Lehrjahre zusammengeführt, Art als Angabe, Lehrjahr am Thema)
      <Fach>/Originale/NN_Thema/…
Ohne Claude – rein mechanisch, mit Journal (rückgängig: akari ordnen --undo alle).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from . import config as C
from . import library as L
from . import organize as O
from .naming import EINGANG, display, is_topic, nfc, number_of, strip_number

_LJ = re.compile(r"^(\d+)\. Lehrjahr$")
OLD_CATS = {"Arbeitsblätter": "arbeitsblatt", "Skripte": "skript", "Material": "material"}
CAT_ORDER = {"arbeitsblatt": 0, "skript": 1, "material": 2}


def _has_content(d: Path) -> bool:
    """Enthält d echte Dateien? Versteckte Dateien (z. B. .directory vom Dateimanager) zählen nicht."""
    return any(f.is_file() and not any(x.startswith(".") for x in f.relative_to(d).parts) for f in d.rglob("*"))


def lehrjahre() -> list[tuple[int, Path]]:
    out = []
    for d in L.root().iterdir():
        m = _LJ.match(d.name)
        if d.is_dir() and m and _has_content(d):
            out.append((int(m.group(1)), d))
    return sorted(out)


def _is_fach(d: Path) -> bool:
    """Sieht schon wie ein Fach im neuen Schema aus (Originale/ oder Themenordner NN_…)?"""
    return any(e.is_dir() and (e.name == C.ORIGINALE or is_topic(e.name)) for e in d.iterdir())


def needed() -> bool:
    return (L.root() / ".schulablage").is_dir() or bool(lehrjahre())


def _rename_state_dir(log):
    old, new = L.root() / ".schulablage", L.root() / C.STATE_DIRNAME
    if old.is_dir() and not new.exists():
        old.rename(new)
        L.State.reset()
        log(f"Status-Ordner: .schulablage → {C.STATE_DIRNAME}")


def _items_of_topic(t: Path, odir: Path, lj: int, state: L.State, start_id: int) -> list[dict]:
    """Ein alter Themenordner → Einheiten (ausgefüllt + Originale zusammen)."""
    items, used = [], set()
    entries: list[tuple[str, Path]] = []
    for e in sorted(t.iterdir(), key=lambda x: nfc(x.name).lower()):
        if e.name.startswith("."):
            continue
        if e.is_dir() and e.name in OLD_CATS:
            entries += [(OLD_CATS[e.name], c) for c in sorted(e.iterdir(), key=lambda x: nfc(x.name).lower())
                        if not c.name.startswith(".")]
        else:
            entries.append((None, e))
    for cat, e in entries:
        if e.is_file() and L.has_filled_sibling(e):
            continue
        filled = e.is_file() and L.is_filled(e)
        origs = L.match_originals(odir, e) if filled else []
        used.update(origs)
        art = "arbeitsblatt" if filled else (cat or L.art_of(e, state))
        items.append({"main": e, "kind": "ausgefuellt" if filled else ("ordner" if e.is_dir() else "datei"),
                      "originale": origs, "art": art, "lehrjahr": lj,
                      "_key": (CAT_ORDER[art] if not filled else 0, number_of(e.name) or 99, nfc(e.name).lower())})
    if odir.is_dir():
        groups: dict[str, list[Path]] = {}
        for o in sorted(odir.rglob("*")):
            if o.is_file() and o not in used:
                groups.setdefault(nfc(o.stem), []).append(o)
        for stem, grp in groups.items():
            grp.sort(key=lambda q: q.suffix.lower() != ".pdf")
            items.append({"main": grp[0], "kind": "original_ohne_ausgefuellt", "originale": grp[1:], "art": "arbeitsblatt",
                          "lehrjahr": lj, "_key": (0, number_of(stem) or 99, stem.lower())})
    items.sort(key=lambda it: it["_key"])
    for i, it in enumerate(items):
        it["id"] = start_id + i
    return items


def plan_all() -> list[dict]:
    """Ein Plan pro (neuem) Fach – alle Lehrjahre zusammengeführt, frühere Lehrjahre zuerst."""
    state = L.State()
    faecher: dict[str, list[tuple[int, Path]]] = {}
    for lj, ljdir in lehrjahre():
        for f in sorted(ljdir.iterdir()):
            if f.is_dir() and not f.name.startswith("."):
                faecher.setdefault(f.name, []).append((lj, f))
    plans = []
    for name, srcs in faecher.items():
        target = L.root() / name
        if target.exists():
            raise RuntimeError(f"{name}/ existiert schon auf oberster Ebene – bitte erst umbenennen")
        items, themen, extra = [], [], []
        for lj, old in srcs:
            odir_root = old / C.ORIGINALE
            for t in sorted((d for d in old.iterdir() if d.is_dir() and not d.name.startswith(".") and d.name != C.ORIGINALE),
                            key=lambda d: (number_of(d.name) or 999, nfc(d.name).lower())):
                its = _items_of_topic(t, odir_root / t.name, lj, state, len(items))
                if not its:
                    continue
                items += its
                themen.append({"name": display(t.name) if is_topic(t.name) else t.name.replace("_", " "),
                               "dateien": [{"id": it["id"], "art": it["art"],
                                            "titel": strip_number(L.base_stem(it["main"]) if it["main"].is_file() else it["main"].name)}
                                           for it in its]})
            loose = [e for e in sorted(old.iterdir()) if e.is_file() and not e.name.startswith(".")]
            if loose:
                its = []
                for e in loose:
                    its.append({"main": e, "kind": "ausgefuellt" if L.is_filled(e) else "datei", "originale": [],
                                "art": L.art_of(e, state), "lehrjahr": lj, "id": len(items) + len(its)})
                items += its
                themen.append({"name": "Sonstiges", "dateien": [{"id": it["id"], "art": it["art"], "titel": strip_number(it["main"].stem)} for it in its]})
            zips = odir_root / "ZIP-Archive"
            if zips.is_dir():
                for z in sorted(zips.iterdir()):
                    extra.append([L.rel(z), f"{name}/{C.ORIGINALE}/ZIP-Archive/{z.name}"])
        pl = O.build_plan(target, items, themen)
        pl["moves"] += extra
        pl["weitere"] = [L.rel(old) for _, old in srcs]
        plans.append(pl)
    return plans


def run(apply: bool, log: Callable[[str], None] = print) -> list[dict]:
    if not needed():
        return []
    _rename_state_dir(log) if apply else None
    if apply:
        # Ordner auf oberster Ebene, die weder Lehrjahr, Eingang noch schon ein Fach sind (z. B. Riedenburg),
        # nie als Fach behandeln
        others = [d.name for d in L.root().iterdir() if d.is_dir() and not d.name.startswith(".")
                  and not _LJ.match(d.name) and d.name != EINGANG and not _is_fach(d)]
        if others:
            L.set_ausgenommen(sorted(L.ausgenommen() | set(others)))
            log("Ausgenommen (kein Fach): " + ", ".join(others))
    plans = plan_all()
    for pl in plans:
        log(O.describe(pl))
        if apply:
            O.apply(pl, log=log, name="umstellung")
    if apply:
        for d in L.root().iterdir():  # leere Lehrjahr-Ordner (auch mit liegengebliebenen Punktdateien) entfernen
            if d.is_dir() and _LJ.match(d.name):
                L.prune_dirs(d, include_self=True)
        L.eingang().mkdir(exist_ok=True)
    return plans
