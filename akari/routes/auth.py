"""Anmelden, Ersteinrichtung, Abmelden."""
from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import config as C
from .. import users
from .common import COOKIE, STATIC, client_ip, login_response, open_root

router = APIRouter()


@router.get("/login", response_class=HTMLResponse)
def login_form():
    if not users.exists_any():
        return RedirectResponse("/setup")
    return (STATIC / "login.html").read_text(encoding="utf-8")


@router.post("/login")
def login(request: Request, name: str = Form(...), passwort: str = Form(...)):
    throttle = request.app.state.throttle
    ip = client_ip(request)
    stamp = throttle.attempt(ip, name)
    if stamp is None:
        return RedirectResponse("/login?gesperrt=1", status_code=303)
    u = users.verify(name, passwort)
    if not u:
        return RedirectResponse("/login?falsch=1", status_code=303)
    throttle.succeeded(ip, name, stamp)
    return login_response(u, request)


@router.get("/setup", response_class=HTMLResponse)
def setup_form():
    if users.exists_any():
        return RedirectResponse("/login")
    return (STATIC / "login.html").read_text(encoding="utf-8").replace("data-mode=\"login\"", "data-mode=\"setup\"")


@router.post("/setup")
def setup(request: Request, name: str = Form(...), passwort: str = Form(...), anzeigename: str = Form("")):
    if users.exists_any():
        raise HTTPException(409, "schon eingerichtet")
    try:  # das erste Konto bekommt die vorhandene Ablage (AKARI_ROOT) und ist Admin
        u = users.create(name, passwort, admin=True, root=C.ROOT, anzeigename=anzeigename)
    except ValueError as e:
        code = "name" if str(e).startswith("Benutzername") else "passwort"
        return RedirectResponse(f"/setup?fehler={code}", status_code=303)
    open_root(request, u.root)
    return login_response(u, request)


@router.post("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp
