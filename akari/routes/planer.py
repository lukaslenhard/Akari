"""Startseite, Fächerliste, Noten, Aufgaben und Präsentationen."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import aufgaben, faecher, noten
from .. import library as L
from .common import safe_path, worker

router = APIRouter()


def _err(fn, *a, **kw):
    """ValueError → 400, KeyError → 404."""
    try:
        return fn(*a, **kw)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "nicht gefunden")


# ---------------------------------------------------------------- Fächer

class FachReq(BaseModel):
    name: str | None = None
    titel: str | None = None
    farbe: str | None = None


class ReihenfolgeReq(BaseModel):
    namen: list[str]


class EinordnenReq(BaseModel):
    entfernen: bool = False


@router.get("/api/faecher")
def api_faecher():
    return [e | {"dateien": faecher.dateien(e["name"])} for e in faecher.liste()]


@router.post("/api/faecher")
def api_fach_neu(req: FachReq):
    return _err(faecher.anlegen, req.name or "", req.titel or "", req.farbe or "")


@router.put("/api/faecher/{name}")
def api_fach_aendern(name: str, req: FachReq, request: Request):
    return _err(faecher.aendern, name, neu=req.name, titel=req.titel, farbe=req.farbe, busy=worker(request).busy())


@router.delete("/api/faecher/{name}")
def api_fach_entfernen(name: str):
    _err(faecher.entfernen, name)
    return {"ok": True}


@router.post("/api/faecher-reihenfolge")
def api_faecher_reihenfolge(req: ReihenfolgeReq):
    faecher.reihenfolge(req.namen)
    return {"ok": True}


@router.post("/api/faecher/{name}/einordnen")
def api_fach_einordnen(name: str, req: EinordnenReq, request: Request):
    """Claude prüft alle Dateien des Fachs; entfernen=True löst das Fach auf (Dateien → andere Fächer)."""
    if faecher.get(name) is None:
        raise HTTPException(404, "Fach nicht gefunden")
    if req.entfernen and len(faecher.namen()) < 2:
        raise HTTPException(400, "Es gibt kein anderes Fach, in das die Dateien wandern könnten")
    return worker(request).submit(L.root() / name, force=True, kind="einordnen", opts={"entfernen": req.entfernen}).to_dict()


# ---------------------------------------------------------------- Noten

class NoteReq(BaseModel):
    fach: str | None = None
    note: str | None = None
    art: str | None = None
    datum: str | None = None
    titel: str | None = None
    notiz: str | None = None


class ArtenReq(BaseModel):
    arten: list[dict]


@router.get("/api/noten")
def api_noten():
    return noten.uebersicht()


@router.post("/api/noten")
def api_note_neu(req: NoteReq):
    return _err(noten.eintragen, req.model_dump(exclude_none=True))


@router.put("/api/noten/{nid}")
def api_note_aendern(nid: str, req: NoteReq):
    return _err(noten.aendern, nid, req.model_dump(exclude_none=True))


@router.delete("/api/noten/{nid}")
def api_note_loeschen(nid: str):
    _err(noten.loeschen, nid)
    return {"ok": True}


@router.put("/api/notenarten")
def api_notenarten(req: ArtenReq):
    return _err(noten.arten_setzen, req.arten)


# ---------------------------------------------------------------- Aufgaben

class AufgabeReq(BaseModel):
    titel: str | None = None
    faellig: str | None = None
    fach: str | None = None
    notiz: str | None = None
    datei: str | None = None
    erledigt: bool | None = None


@router.get("/api/aufgaben")
def api_aufgaben():
    return aufgaben.alle()


@router.post("/api/aufgaben")
def api_aufgabe_neu(req: AufgabeReq):
    return _err(aufgaben.anlegen, req.model_dump(exclude_unset=True))


@router.put("/api/aufgaben/{aid}")
def api_aufgabe_aendern(aid: str, req: AufgabeReq):
    return _err(aufgaben.aendern, aid, req.model_dump(exclude_unset=True))


@router.delete("/api/aufgaben/{aid}")
def api_aufgabe_loeschen(aid: str):
    _err(aufgaben.loeschen, aid)
    return {"ok": True}


# ---------------------------------------------------------------- Startseite

def _zuletzt(n: int = 8) -> list[dict]:
    """Zuletzt hinzugefügte bzw. bearbeitete Dateien (nach Zeitstempel im Status), die es noch gibt."""
    state = L.State()
    out = []
    for rel, st in sorted(state.files().items(), key=lambda kv: kv[1].get("ts", ""), reverse=True):
        if st.get("status") == "bestand" or "/" not in rel:
            continue
        p = L.root() / rel
        if not p.exists() or L.is_hidden(p) or L.location(p).originale:
            continue
        out.append({"rel": rel, "name": L.display(L.base_stem(p)) if p.is_file() else L.display(p.name),
                    "fach": rel.split("/", 1)[0], "ts": st.get("ts", ""), "status": st.get("status", ""),
                    "art": st.get("art", ""), "typ": p.suffix.lower().lstrip(".") if p.is_file() else "ordner"})
        if len(out) >= n:
            break
    return out


@router.get("/api/start")
def api_start(request: Request):
    heute = time.strftime("%Y-%m-%d")
    offen = [a for a in aufgaben.alle() if not a["erledigt"]]
    tree = L.tree(L.State(), worker(request).busy())
    blaetter = {}
    for f in tree:
        n = sum(1 for t in f["themen"] for d in t["dateien"]
                if d["art"] == "arbeitsblatt" and not d["filled"] and d["fillable"]
                and d["status"] not in ("in_arbeit", "warteschlange", "kein_arbeitsblatt"))
        if n:
            blaetter[f["name"]] = n
    jobs = worker(request).jobs_for_root()
    return {"heute": heute, "aufgaben": offen[:12], "aufgaben_offen": len(offen),
            "ueberfaellig": sum(1 for a in offen if a["faellig"] and a["faellig"][:10] < heute),
            "noten": noten.uebersicht(), "faecher": faecher.liste(), "zuletzt": _zuletzt(),
            "offene_blaetter": blaetter, "auftraege": sum(1 for j in jobs if j["status"] in ("wartet", "läuft"))}


# ---------------------------------------------------------------- Präsentationen

class PraesiReq(BaseModel):
    rel: str
    thema: str = ""
    folien: int = 8
    dauer: int = 10
    hinweise: str = ""


class RelReq(BaseModel):
    rel: str


@router.post("/api/praesentation")
def api_praesentation(req: PraesiReq, request: Request):
    from ..summary import kind_of
    p = safe_path(req.rel)
    if kind_of(p) != "thema":
        raise HTTPException(400, "Eine Präsentation entsteht immer in einem Thema")
    opts = {"thema": req.thema[:200], "folien": req.folien, "dauer": req.dauer, "hinweise": req.hinweise[:1500]}
    return worker(request).submit(p, force=True, kind="praesentation", opts=opts).to_dict()


@router.post("/api/vortrag")
def api_vortrag(req: RelReq, request: Request):
    from ..praesentation import SLIDE_TYPES
    p = safe_path(req.rel)
    if not p.is_file() or p.suffix.lower() not in SLIDE_TYPES:
        raise HTTPException(400, "Vortrag vorbereiten geht für Präsentationen (PPTX, ODP, PPT) und PDFs")
    return worker(request).submit(p, force=True, kind="vortrag").to_dict()
