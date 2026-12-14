"""Dateibaum, Dateien ausliefern, Viewer und Aktionen auf vorhandenen Dateien."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import library as L
from .. import viewer
from ..naming import ARTEN
from ..organize import ablegen, umkategorisieren, ziel
from .common import INLINE_TYPES, Wahl, check_wahl, safe_path, worker

router = APIRouter()


class IdReq(BaseModel):
    id: str


class RelReq(BaseModel):
    rel: str


class UmordnenReq(Wahl):
    rel: str


@router.get("/api/tree")
def api_tree(request: Request):
    from .. import faecher
    return {"faecher": faecher.annotate(L.tree(L.State(), worker(request).busy())), "arten": ARTEN}


@router.get("/api/jobs")
def api_jobs(request: Request):
    return worker(request).jobs_for_root()


@router.get("/files/{relpath:path}")
def files(relpath: str):
    p = safe_path(relpath)
    if not p.is_file():
        raise HTTPException(404)
    # nur PDFs und Rasterbilder direkt anzeigen – HTML/SVG & Co. würden sonst als Skript in Akari laufen
    inline = p.suffix.lower() in INLINE_TYPES
    return FileResponse(p, filename=p.name, content_disposition_type="inline" if inline else "attachment",
                        headers={"X-Content-Type-Options": "nosniff"})


@router.post("/api/fill")
def api_fill(req: RelReq, request: Request):
    p = safe_path(req.rel)
    if not p.is_file():
        raise HTTPException(404, "Datei nicht gefunden")
    return worker(request).submit(p, force=True).to_dict()


@router.post("/api/loeschen")
def api_loeschen(req: RelReq, request: Request):
    """In den Papierkorb (.akari/papierkorb) – mit Rückgängig."""
    from .. import trash
    try:
        return trash.delete(safe_path(req.rel), busy=worker(request).busy())
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/wiederherstellen")
def api_wiederherstellen(req: IdReq):
    from .. import trash
    try:
        return {"pfade": trash.restore(req.id)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/zusammenfassung")
def api_zusammenfassung(req: RelReq, request: Request):
    """Zusammenfassung für ein Thema oder ein Fach im Hintergrund erstellen lassen."""
    from ..summary import kind_of
    p = safe_path(req.rel)
    if kind_of(p) is None:
        raise HTTPException(400, "Zusammenfassen geht nur für ein Fach oder ein Thema")
    return worker(request).submit(p, force=True, kind="zusammenfassung").to_dict()


@router.post("/api/ignore")
def api_ignore(req: RelReq):
    p = umkategorisieren(safe_path(req.rel), "skript")
    L.State().set(L.rel(p), "kein_arbeitsblatt", "manuell als Skript markiert", art="skript")
    return {"ok": True, "rel": L.rel(p)}


@router.post("/api/umordnen")
def api_umordnen(req: UmordnenReq):
    """Fach/Thema/Art/Titel einer vorhandenen Datei ändern (Originale wandern mit)."""
    check_wahl(req)
    p = safe_path(req.rel)
    try:
        new = ablegen(p, req.model_dump(exclude={"rel"}))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"rel": L.rel(new)}


@router.post("/api/umordnen/vorschau")
def api_umordnen_vorschau(req: UmordnenReq):
    p = safe_path(req.rel)
    try:
        z = ziel(p, req.model_dump(exclude={"rel"}))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"pfad": z["pfad"].relative_to(L.root()).as_posix(), "neu_fach": z["neu_fach"], "neu_thema": z["neu_thema"]}


@router.get("/api/view")
def api_view(rel: str):
    p = safe_path(rel)
    if not p.is_file():
        raise HTTPException(404)
    suf = p.suffix.lower()
    if suf in L.IMAGES:
        return {"rel": rel, "kind": "image"}
    if suf not in L.VIEWABLE:
        return {"rel": rel, "kind": "other"}
    try:
        pages = viewer.page_sizes(p)
    except Exception as e:
        raise HTTPException(422, f"Kann nicht angezeigt werden: {e}")
    info = {"rel": rel, "kind": "pdf", "pages": pages}
    if L.is_filled(p):
        origs = [o for o in L.originals_for(p) if o.suffix.lower() in L.VIEWABLE]
        if origs:
            info["original"] = L.rel(origs[0])
            info["orig_pages"] = viewer.page_sizes(origs[0])
    return info


@router.get("/render")
def render_page(rel: str, p: int = 0, w: int = 900):
    path = safe_path(rel)
    if not path.is_file():
        raise HTTPException(404)
    try:
        png = viewer.render(path, p, max(200, min(w, 2400)))
    except (IndexError, ValueError):
        raise HTTPException(404)
    return FileResponse(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})
