"""Drop-Fenster: neue Dateien hochladen, einordnen, ablegen oder verwerfen."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from .. import inbox
from .. import library as L
from .. import viewer
from .common import Wahl, check_wahl, worker

router = APIRouter()


class AblegenReq(Wahl):
    ausfuellen: bool = False


def _item(item_id: str) -> Path:
    try:
        return inbox.path_of(item_id)
    except KeyError:
        raise HTTPException(404, "nicht (mehr) vorhanden")


@router.post("/api/neu")
def api_neu(files: list[UploadFile] = File(...), fach: str = Form(""), auto: bool = Form(False)):
    out = []
    for f in files:
        try:
            out += inbox.add(f.filename, f.file, fach=fach.strip() or None, auto=auto)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return {"items": out}


@router.post("/api/neu/stueck")
def api_neu_stueck(datei: UploadFile = File(...), id: str = Form(...), index: int = Form(...), total: int = Form(...),
                   name: str = Form(...), fach: str = Form(""), auto: bool = Form(False)):
    try:
        out = inbox.add_chunk(id, index, total, name, datei.file, fach=fach.strip() or None, auto=auto)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"items": out or [], "fertig": out is not None}


@router.get("/api/neu/log")
def api_neu_log():
    return {"einsortiert": inbox.auto_log()}


@router.get("/api/neu")
def api_neu_list():
    return inbox.listing()


@router.post("/api/neu/{item_id}/vorschau")
def api_neu_vorschau(item_id: str, w: Wahl):
    _item(item_id)
    try:
        return inbox.vorschau(item_id, w.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/neu/{item_id}/ablegen")
def api_neu_ablegen(item_id: str, req: AblegenReq, request: Request):
    _item(item_id)
    check_wahl(req)
    try:
        return inbox.commit(item_id, req.model_dump(exclude={"ausfuellen"}), req.ausfuellen, worker(request))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/api/neu/{item_id}")
def api_neu_weg(item_id: str):
    _item(item_id)
    inbox.discard(item_id)
    return {"ok": True}


@router.get("/api/neu/{item_id}/seite")
def api_neu_seite(item_id: str, p: int = 0, w: int = 400):
    path = _item(item_id)
    if path.suffix.lower() in L.IMAGES:
        return FileResponse(path)
    try:
        return FileResponse(viewer.render(path, p, max(200, min(w, 1600))), media_type="image/png")
    except Exception:
        raise HTTPException(404)
