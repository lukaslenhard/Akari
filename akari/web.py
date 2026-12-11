"""Web-App (FastAPI): Anmeldung, eigene Ablage pro Konto, Drop-Fenster, Viewer, Aufträge, Hotaru-Farben."""
from __future__ import annotations

import json
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

from . import config as C
from . import inbox
from . import library as L
from . import claude_login, settings, users, viewer
from .naming import ARTEN
from .organize import ablegen, umkategorisieren, ziel
from .pipeline import Worker, reset_stuck
from .watch import Watcher

STATIC = Path(__file__).parent / "static"
COOKIE = "akari_session"
LOGIN_WINDOW = 15 * 60          # Sekunden
LOGIN_MAX_PER_IP = 5            # Fehlversuche pro IP im Fenster
LOGIN_MAX_PER_NAME = 20         # Fehlversuche pro Benutzername im Fenster (verteilte Angriffe)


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
INLINE_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
PUBLIC = {"/login", "/setup", "/theme.css", "/logo.svg", "/favicon.ico"}

# Hotaru-Palette (Stand bei der Einrichtung) – falls ~/.cache/hotaru/palette.json fehlt
DEFAULT_PALETTE = {"base": "0b0e13", "mantle": "191c20", "surface": "272a2f", "overlay": "32353a", "text": "e1e2e8",
                   "subtext": "8d9199", "ember": "a1c9fd", "gold": "c8e0ff", "sand": "bbc7db", "rose": "d7bde4",
                   "red": "d05a69", "sage": "90b07a", "ash": "5f6369", "bronze": "657e9f", "app_glass": 0.78}


class RelReq(BaseModel):
    rel: str


class SettingsReq(BaseModel):
    backend: str


class CodeReq(BaseModel):
    code: str


class KeyReq(BaseModel):
    key: str


class Wahl(BaseModel):
    fach: str
    thema: str
    art: str
    titel: str
    lehrjahr: int | None = None


class AblegenReq(Wahl):
    ausfuellen: bool = False


class UmordnenReq(Wahl):
    rel: str


class NewUserReq(BaseModel):
    name: str
    passwort: str
    anzeigename: str = ""
    admin: bool = False


class PwReq(BaseModel):
    alt: str = ""
    neu: str
    name: str | None = None   # Admin setzt das Passwort einer anderen Person


def palette() -> dict:
    try:
        p = json.loads(C.PALETTE.read_text(encoding="utf-8"))
        return DEFAULT_PALETTE | {k: v for k, v in p.items() if isinstance(v, (str, int, float))}
    except (OSError, ValueError):
        return dict(DEFAULT_PALETTE)


def _hex(v) -> str:
    v = str(v).lstrip("#")
    return "#" + v if re.fullmatch(r"[0-9a-fA-F]{6}", v) else "#888888"


def create_app(watch: bool = False) -> FastAPI:
    worker = Worker()
    watchers: dict[Path, Watcher] = {}

    def start_watch(root: Path):
        if watch and root not in watchers:
            w = Watcher(worker, root=root)
            watchers[root] = w
            w.start()

    def prepare(root: Path):
        with L.use_root(root):
            from . import migrate
            if migrate.needed():  # alte Schulablage-Struktur → einmalig umstellen (mit Journal)
                migrate.run(apply=True)
            state = L.State()
            if not state.initialized:
                n = L.baseline(state)
                print(f"{root}: {n} vorhandene Datei(en) als Bestand gemerkt.")
            reset_stuck(state)
            if watch:  # den Ordner „Eingang“ gibt es nur, wenn er auch überwacht wird (Desktop)
                L.eingang().mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker.start()
        for u in users.all_users():
            prepare(u.root)
            start_watch(u.root)
        yield

    app = FastAPI(title="Akari", lifespan=lifespan)
    app.state.worker = worker

    # ------------------------------------------------ Anmeldung: setzt die Ablage der Person für die Anfrage
    @app.middleware("http")
    async def auth(request: Request, call_next):
        path = request.url.path
        if path in PUBLIC:
            return await call_next(request)
        if not users.exists_any():
            return RedirectResponse("/setup") if not path.startswith("/api/") else JSONResponse({"detail": "noch kein Konto"}, 401)
        user = users.check_session(request.cookies.get(COOKIE))
        if not user:
            if path.startswith(("/api/", "/files/", "/render")):
                return JSONResponse({"detail": "nicht angemeldet"}, status_code=401)
            return RedirectResponse("/login")
        request.state.user = user
        with L.use_root(user.root):
            return await call_next(request)

    def me(request: Request) -> users.User:
        return request.state.user

    def admin(request: Request) -> users.User:
        u = me(request)
        if not u.admin:
            raise HTTPException(403, "nur für Admins")
        return u

    throttle = LoginThrottle()
    app.state.throttle = throttle

    def _set_session(resp: Response, u: users.User, request: Request):
        resp.set_cookie(COOKIE, users.make_session(u), httponly=True, samesite="lax", secure=is_https(request),
                        max_age=C.SESSION_DAYS * 86400)

    def _login_response(u: users.User, request: Request) -> Response:
        resp = RedirectResponse("/", status_code=303)
        _set_session(resp, u, request)
        return resp

    @app.get("/login", response_class=HTMLResponse)
    def login_form():
        if not users.exists_any():
            return RedirectResponse("/setup")
        return (STATIC / "login.html").read_text(encoding="utf-8")

    @app.post("/login")
    def login(request: Request, name: str = Form(...), passwort: str = Form(...)):
        ip = client_ip(request)
        stamp = throttle.attempt(ip, name)
        if stamp is None:
            return RedirectResponse("/login?gesperrt=1", status_code=303)
        u = users.verify(name, passwort)
        if not u:
            return RedirectResponse("/login?falsch=1", status_code=303)
        throttle.succeeded(ip, name, stamp)
        return _login_response(u, request)

    @app.get("/setup", response_class=HTMLResponse)
    def setup_form():
        if users.exists_any():
            return RedirectResponse("/login")
        return (STATIC / "login.html").read_text(encoding="utf-8").replace("data-mode=\"login\"", "data-mode=\"setup\"")

    @app.post("/setup")
    def setup(request: Request, name: str = Form(...), passwort: str = Form(...), anzeigename: str = Form("")):
        if users.exists_any():
            raise HTTPException(409, "schon eingerichtet")
        try:  # das erste Konto bekommt die vorhandene Ablage (AKARI_ROOT) und ist Admin
            u = users.create(name, passwort, admin=True, root=C.ROOT, anzeigename=anzeigename)
        except ValueError as e:
            code = "name" if str(e).startswith("Benutzername") else "passwort"
            return RedirectResponse(f"/setup?fehler={code}", status_code=303)
        prepare(u.root)
        start_watch(u.root)
        return _login_response(u, request)

    @app.post("/logout")
    def logout():
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(COOKIE)
        return resp

    # ------------------------------------------------ Hotaru-Design
    @app.get("/theme.css")
    def theme_css():
        p = palette()
        roles = ["base", "mantle", "surface", "overlay", "text", "subtext", "ember", "gold", "sand", "rose", "red", "sage",
                 "ash", "bronze"]
        css = ":root {\n" + "".join(f"  --{r}: {_hex(p.get(r, DEFAULT_PALETTE[r]))};\n" for r in roles)
        try:
            glass = float(p.get("app_glass", 0.78)) if p.get("glass", True) else 1.0
        except (TypeError, ValueError):
            glass = 0.78
        css += f"  --glass: {max(0.4, min(glass, 1.0))};\n}}\n"
        return Response(css, media_type="text/css", headers={"Cache-Control": "no-cache"})

    @app.get("/logo.svg")
    def logo():
        tpl = Path("~/.config/hotaru/templates/logo.svg").expanduser()
        src = tpl if tpl.exists() else STATIC / "logo.svg"
        svg = "\n".join(l for l in src.read_text(encoding="utf-8").splitlines() if not l.startswith("#tpl"))
        p = palette()
        svg = re.sub(r"\{\{(\w+)\}\}", lambda m: _hex(p.get(m.group(1), "888888")).lstrip("#"), svg)
        return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico")
    def favicon():
        return RedirectResponse("/logo.svg")

    # ------------------------------------------------ Seiten & Daten
    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/api/me")
    def api_me(request: Request):
        u = me(request)
        return {"name": u.name, "anzeigename": u.anzeigename, "admin": u.admin, "watch": watch}

    @app.get("/api/tree")
    def api_tree():
        return {"faecher": L.tree(L.State(), worker.busy()), "arten": ARTEN}

    @app.get("/api/settings")
    def api_settings():
        return settings.info()

    @app.post("/api/settings")
    def api_set_settings(req: SettingsReq, request: Request):
        admin(request)
        if C.BACKEND:
            raise HTTPException(409, "Backend ist per AKARI_BACKEND fest eingestellt")
        try:
            settings.set_backend(req.backend)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return settings.info()

    # ------------------------------------------------ Claude-Zugang (Admin)
    def _claude_state() -> dict:
        return claude_login.status() | settings.info()

    def _login_call(fn, *a):
        try:
            return fn(*a)
        except claude_login.LoginError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/claude")
    def api_claude(request: Request):
        admin(request)
        return _claude_state()

    @app.post("/api/claude/abo/start")
    def api_claude_start(request: Request):
        admin(request)
        return {"url": _login_call(claude_login.start)}

    @app.post("/api/claude/abo/code")
    def api_claude_code(req: CodeReq, request: Request):
        admin(request)
        _login_call(claude_login.finish, req.code)
        return _claude_state()

    @app.post("/api/claude/abo/abbrechen")
    def api_claude_cancel(request: Request):
        admin(request)
        claude_login.cancel()
        return {"ok": True}

    @app.post("/api/claude/api")
    def api_claude_key(req: KeyReq, request: Request):
        admin(request)
        _login_call(claude_login.set_api_key, req.key)
        return _claude_state()

    @app.delete("/api/claude/{which}")
    def api_claude_forget(which: str, request: Request):
        admin(request)
        if which not in ("abo", "api"):
            raise HTTPException(404)
        claude_login.forget(which)
        return _claude_state()

    @app.get("/api/jobs")
    def api_jobs():
        return worker.jobs_for_root()

    def _path(rel: str, must_exist: bool = True) -> Path:
        try:
            p = L.safe_path(rel)
        except ValueError:
            raise HTTPException(404)
        if L.is_hidden(p) or (must_exist and not p.exists()) or p == L.root():
            raise HTTPException(404)
        return p

    @app.get("/files/{relpath:path}")
    def files(relpath: str):
        p = _path(relpath)
        if not p.is_file():
            raise HTTPException(404)
        # nur PDFs und Rasterbilder direkt anzeigen – HTML/SVG & Co. würden sonst als Skript in Akari laufen
        inline = p.suffix.lower() in INLINE_TYPES
        return FileResponse(p, filename=p.name, content_disposition_type="inline" if inline else "attachment",
                            headers={"X-Content-Type-Options": "nosniff"})

    # ------------------------------------------------ Aktionen auf vorhandenen Dateien
    @app.post("/api/fill")
    def api_fill(req: RelReq):
        p = _path(req.rel)
        if not p.is_file():
            raise HTTPException(404, "Datei nicht gefunden")
        return worker.submit(p, force=True).to_dict()

    @app.post("/api/ignore")
    def api_ignore(req: RelReq):
        p = umkategorisieren(_path(req.rel), "skript")
        L.State().set(L.rel(p), "kein_arbeitsblatt", "manuell als Skript markiert", art="skript")
        return {"ok": True, "rel": L.rel(p)}

    def _check_wahl(w: Wahl):
        if w.art not in ARTEN:
            raise HTTPException(400, "unbekannte Art")
        for k in ("fach", "thema", "titel"):
            if not getattr(w, k).strip():
                raise HTTPException(400, f"{k.capitalize()} fehlt")

    @app.post("/api/umordnen")
    def api_umordnen(req: UmordnenReq):
        """Fach/Thema/Art/Titel einer vorhandenen Datei ändern (Originale wandern mit)."""
        _check_wahl(req)
        p = _path(req.rel)
        try:
            new = ablegen(p, req.model_dump(exclude={"rel"}))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"rel": L.rel(new)}

    @app.post("/api/umordnen/vorschau")
    def api_umordnen_vorschau(req: UmordnenReq):
        p = _path(req.rel)
        try:
            z = ziel(p, req.model_dump(exclude={"rel"}))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"pfad": z["pfad"].relative_to(L.root()).as_posix(), "neu_fach": z["neu_fach"], "neu_thema": z["neu_thema"]}

    # ------------------------------------------------ Drop-Fenster (neue Dateien)
    @app.post("/api/neu")
    def api_neu(files: list[UploadFile] = File(...), fach: str = Form(""), auto: bool = Form(False)):
        out = []
        for f in files:
            try:
                out += inbox.add(f.filename, f.file, fach=fach.strip() or None, auto=auto)
            except ValueError as e:
                raise HTTPException(400, str(e))
        return {"items": out}

    @app.post("/api/neu/stueck")
    def api_neu_stueck(datei: UploadFile = File(...), id: str = Form(...), index: int = Form(...), total: int = Form(...),
                       name: str = Form(...), fach: str = Form(""), auto: bool = Form(False)):
        try:
            out = inbox.add_chunk(id, index, total, name, datei.file, fach=fach.strip() or None, auto=auto)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"items": out or [], "fertig": out is not None}

    @app.get("/api/neu/log")
    def api_neu_log():
        return {"einsortiert": inbox.auto_log()}

    @app.get("/api/neu")
    def api_neu_list():
        return inbox.listing()

    def _item(item_id: str) -> Path:
        try:
            return inbox.path_of(item_id)
        except KeyError:
            raise HTTPException(404, "nicht (mehr) vorhanden")

    @app.post("/api/neu/{item_id}/vorschau")
    def api_neu_vorschau(item_id: str, w: Wahl):
        _item(item_id)
        try:
            return inbox.vorschau(item_id, w.model_dump())
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/neu/{item_id}/ablegen")
    def api_neu_ablegen(item_id: str, req: AblegenReq):
        _item(item_id)
        _check_wahl(req)
        try:
            return inbox.commit(item_id, req.model_dump(exclude={"ausfuellen"}), req.ausfuellen, worker)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/neu/{item_id}")
    def api_neu_weg(item_id: str):
        _item(item_id)
        inbox.discard(item_id)
        return {"ok": True}

    @app.get("/api/neu/{item_id}/seite")
    def api_neu_seite(item_id: str, p: int = 0, w: int = 400):
        path = _item(item_id)
        if path.suffix.lower() in L.IMAGES:
            return FileResponse(path)
        try:
            return FileResponse(viewer.render(path, p, max(200, min(w, 1600))), media_type="image/png")
        except Exception:
            raise HTTPException(404)

    # ------------------------------------------------ Viewer
    @app.get("/api/view")
    def api_view(rel: str):
        p = _path(rel)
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

    @app.get("/render")
    def render_page(rel: str, p: int = 0, w: int = 900):
        path = _path(rel)
        if not path.is_file():
            raise HTTPException(404)
        try:
            png = viewer.render(path, p, max(200, min(w, 2400)))
        except (IndexError, ValueError):
            raise HTTPException(404)
        return FileResponse(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    # ------------------------------------------------ Konten
    @app.get("/api/users")
    def api_users(request: Request):
        admin(request)
        return [{"name": u.name, "anzeigename": u.anzeigename, "admin": u.admin, "ablage": str(u.root)} for u in users.all_users()]

    @app.post("/api/users")
    def api_add_user(req: NewUserReq, request: Request):
        admin(request)
        try:
            u = users.create(req.name, req.passwort, admin=req.admin, anzeigename=req.anzeigename)
        except ValueError as e:
            raise HTTPException(400, str(e))
        prepare(u.root)
        start_watch(u.root)
        return {"name": u.name}

    @app.delete("/api/users/{name}")
    def api_del_user(name: str, request: Request):
        if admin(request).name == name:
            raise HTTPException(400, "Das eigene Konto kann man hier nicht löschen")
        try:
            users.delete(name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/passwort")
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
            _set_session(resp, users.get(u.name), request)
        return resp

    return app
