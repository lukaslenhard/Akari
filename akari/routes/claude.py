"""Claude-Zugang und Ausfüll-Backend (Einstellungen ändern nur Admins)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import config as C
from .. import claude_login, settings
from .common import admin

router = APIRouter()


class SettingsReq(BaseModel):
    backend: str


class CodeReq(BaseModel):
    code: str


class KeyReq(BaseModel):
    key: str


def _claude_state() -> dict:
    return claude_login.status() | settings.info()


def _login_call(fn, *a):
    try:
        return fn(*a)
    except claude_login.LoginError as e:
        raise HTTPException(400, str(e))


@router.get("/api/settings")
def api_settings():
    return settings.info()


@router.post("/api/settings")
def api_set_settings(req: SettingsReq, request: Request):
    admin(request)
    if C.BACKEND:
        raise HTTPException(409, "Backend ist per AKARI_BACKEND fest eingestellt")
    try:
        settings.set_backend(req.backend)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return settings.info()


@router.get("/api/claude")
def api_claude(request: Request):
    admin(request)
    return _claude_state()


@router.post("/api/claude/abo/start")
def api_claude_start(request: Request):
    admin(request)
    return {"url": _login_call(claude_login.start)}


@router.post("/api/claude/abo/code")
def api_claude_code(req: CodeReq, request: Request):
    admin(request)
    _login_call(claude_login.finish, req.code)
    return _claude_state()


@router.post("/api/claude/abo/abbrechen")
def api_claude_cancel(request: Request):
    admin(request)
    claude_login.cancel()
    return {"ok": True}


@router.post("/api/claude/api")
def api_claude_key(req: KeyReq, request: Request):
    admin(request)
    _login_call(claude_login.set_api_key, req.key)
    return _claude_state()


@router.delete("/api/claude/{which}")
def api_claude_forget(which: str, request: Request):
    admin(request)
    if which not in ("abo", "api"):
        raise HTTPException(404)
    claude_login.forget(which)
    return _claude_state()
