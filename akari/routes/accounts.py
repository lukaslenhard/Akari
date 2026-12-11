"""Eigenes Konto und Kontenverwaltung (Admin)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import users
from .common import admin, me, open_root, set_session

router = APIRouter()


class NewUserReq(BaseModel):
    name: str
    passwort: str
    anzeigename: str = ""
    admin: bool = False


class PwReq(BaseModel):
    alt: str = ""
    neu: str
    name: str | None = None   # Admin setzt das Passwort einer anderen Person


@router.get("/api/me")
def api_me(request: Request):
    u = me(request)
    return {"name": u.name, "anzeigename": u.anzeigename, "admin": u.admin, "watch": request.app.state.watch}


@router.get("/api/users")
def api_users(request: Request):
    admin(request)
    return [{"name": u.name, "anzeigename": u.anzeigename, "admin": u.admin, "ablage": str(u.root)} for u in users.all_users()]


@router.post("/api/users")
def api_add_user(req: NewUserReq, request: Request):
    admin(request)
    try:
        u = users.create(req.name, req.passwort, admin=req.admin, anzeigename=req.anzeigename)
    except ValueError as e:
        raise HTTPException(400, str(e))
    open_root(request, u.root)
    return {"name": u.name}


@router.delete("/api/users/{name}")
def api_del_user(name: str, request: Request):
    if admin(request).name == name:
        raise HTTPException(400, "Das eigene Konto kann man hier nicht löschen")
    try:
        users.delete(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/api/passwort")
def api_pw(req: PwReq, request: Request):
    u = me(request)
    target = req.name or u.name
    if target != u.name:
        admin(request)
        if not users.get(target):
            raise HTTPException(404)
    elif not users.verify(u.name, req.alt):
        raise HTTPException(400, "Altes Passwort stimmt nicht")
    try:
        users.set_password(target, req.neu)
    except ValueError as e:
        raise HTTPException(400, str(e))
    resp = JSONResponse({"ok": True})
    if target == u.name:  # eigene Sitzung mit neuem Passwort weiterführen
        set_session(resp, users.get(u.name), request)
    return resp
