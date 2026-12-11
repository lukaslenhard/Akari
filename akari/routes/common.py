"""Gemeinsames für alle Router: Sitzung, Anmelde-Bremse, Zugriffsprüfungen, sichere Pfade."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel

from .. import config as C
from .. import library as L
from .. import users
from ..naming import ARTEN
from ..pipeline import Worker

STATIC = Path(__file__).parent.parent / "static"
COOKIE = "akari_session"
LOGIN_WINDOW = 15 * 60          # Sekunden
LOGIN_MAX_PER_IP = 5            # Fehlversuche pro IP im Fenster
LOGIN_MAX_PER_NAME = 20         # Fehlversuche pro Benutzername im Fenster (verteilte Angriffe)
INLINE_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
PUBLIC = {"/login", "/setup", "/theme.css", "/logo.svg", "/favicon.ico"}


class LoginThrottle:
    """Bremst Passwort-Raten: zu viele Fehlversuche → für LOGIN_WINDOW gesperrt (nur im Speicher)."""

    def __init__(self):
        self.fails: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        ts = [t for t in self.fails.get(key, []) if now - t < LOGIN_WINDOW]
        if ts:
            self.fails[key] = ts
        else:
            self.fails.pop(key, None)
        return ts

    def attempt(self, ip: str, name: str) -> float | None:
        """Zählt den Versuch sofort (atomar, auch bei parallelen Anfragen) – None = gesperrt."""
        now = time.time()
        keys = ("ip:" + ip, "name:" + name.strip().lower())
        with self.lock:
            if (len(self._recent(keys[0], now)) >= LOGIN_MAX_PER_IP
                    or len(self._recent(keys[1], now)) >= LOGIN_MAX_PER_NAME):
                return None
            for k in keys:
                self.fails.setdefault(k, []).append(now)
            return now

    def succeeded(self, ip: str, name: str, stamp: float):
        """Ein erfolgreicher Login nimmt nur seinen eigenen Versuch zurück, nicht frühere Fehlversuche."""
        with self.lock:
            for k in ("ip:" + ip, "name:" + name.strip().lower()):
                ts = self.fails.get(k)
                if ts and stamp in ts:
                    ts.remove(stamp)


def client_ip(request: Request) -> str:
    """Hinter dem Cloudflare-Tunnel steht die echte Adresse in CF-Connecting-IP – aber nur einem bekannten Proxy glauben."""
    peer = request.client.host if request.client else "?"
    if peer in C.TRUSTED_PROXIES:
        return (request.headers.get("cf-connecting-ip") or peer).strip()
    return peer


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


def set_session(resp: Response, u: users.User, request: Request):
    resp.set_cookie(COOKIE, users.make_session(u), httponly=True, samesite="lax", secure=is_https(request),
                    max_age=C.SESSION_DAYS * 86400)


def login_response(u: users.User, request: Request) -> Response:
    resp = RedirectResponse("/", status_code=303)
    set_session(resp, u, request)
    return resp


def me(request: Request) -> users.User:
    return request.state.user


def admin(request: Request) -> users.User:
    u = me(request)
    if not u.admin:
        raise HTTPException(403, "nur für Admins")
    return u


def worker(request: Request) -> Worker:
    return request.app.state.worker


def open_root(request: Request, root: Path):
    """Ablage eines (neuen) Kontos vorbereiten und ggf. überwachen."""
    request.app.state.open_root(root)


def safe_path(rel: str) -> Path:
    try:
        p = L.safe_path(rel)
    except ValueError:
        raise HTTPException(404)
    if L.is_hidden(p) or not p.exists() or p == L.root():
        raise HTTPException(404)
    return p


class Wahl(BaseModel):
    fach: str
    thema: str
    art: str
    titel: str
    lehrjahr: int | None = None


def check_wahl(w: Wahl):
    if w.art not in ARTEN:
        raise HTTPException(400, "unbekannte Art")
    for k in ("fach", "thema", "titel"):
        if not getattr(w, k).strip():
            raise HTTPException(400, f"{k.capitalize()} fehlt")
