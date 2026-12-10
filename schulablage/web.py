"""Web-App (FastAPI): Übersicht, Upload, PDF-Ansicht, Jobs."""
from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import config as C
from . import library as L
from .pipeline import Worker, reset_stuck
from .watch import Watcher

STATIC = Path(__file__).parent / "static"
MAX_UPLOAD = 150 * 1024 * 1024


def create_app(watch: bool = False) -> FastAPI:
    worker = Worker()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state = L.State()
        if not state.initialized:
            n = L.baseline(state)
            print(f"Erster Start: {n} vorhandene Datei(en) als Bestand gemerkt (werden nicht automatisch ausgefüllt).")
        reset_stuck(state)
        worker.start()
        if watch:
            Watcher(worker).start()
        yield

    app = FastAPI(title="Schulablage", lifespan=lifespan)
    app.state.worker = worker

    # ------------------------------------------------ optionaler Zugangsschutz
    @app.middleware("http")
    async def auth(request: Request, call_next):
        if not C.TOKEN or request.url.path == "/login":
            return await call_next(request)
        given = request.cookies.get("sa_token") or request.headers.get("authorization", "").removeprefix("Bearer ")
        if given and hmac.compare_digest(given, C.TOKEN):
            return await call_next(request)
        if request.url.path.startswith("/api/") or request.url.path.startswith("/files/"):
            return JSONResponse({"detail": "nicht angemeldet"}, status_code=401)
        return RedirectResponse("/login")

    @app.get("/login", response_class=HTMLResponse)
    def login_form():
        return (STATIC / "login.html").read_text(encoding="utf-8")

    @app.post("/login")
    def login(token: str = Form(...)):
        if not C.TOKEN or not hmac.compare_digest(token, C.TOKEN):
            return RedirectResponse("/login?falsch=1", status_code=303)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie("sa_token", token, httponly=True, samesite="strict", max_age=60 * 60 * 24 * 90)
        return resp

    # ------------------------------------------------ Seiten & Daten
    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/api/tree")
    def api_tree():
        return {"root": str(L.root()), "model": C.MODEL, "watch": watch,
                "lehrjahre": L.tree(L.State(), worker.busy())}

    @app.get("/api/jobs")
    def api_jobs():
        with worker.lock:
            return [j.to_dict() for j in reversed(worker.jobs.values())]

    @app.get("/files/{relpath:path}")
    def files(relpath: str):
        try:
            p = L.safe_path(relpath)
        except ValueError:
            raise HTTPException(404)
        if not p.is_file() or C.STATE_DIRNAME in p.relative_to(L.root()).parts:
            raise HTTPException(404)
        return FileResponse(p, content_disposition_type="inline")

    # ------------------------------------------------ Aktionen
    class FillReq(BaseModel):
        rel: str

    @app.post("/api/fill")
    def api_fill(req: FillReq):
        try:
            p = L.safe_path(req.rel)
        except ValueError:
            raise HTTPException(400, "ungültiger Pfad")
        if not p.is_file():
            raise HTTPException(404, "Datei nicht gefunden")
        return worker.submit(p, force=True).to_dict()

    @app.post("/api/ignore")
    def api_ignore(req: FillReq):
        p = L.safe_path(req.rel)
        L.State().set(L.rel(p), "kein_arbeitsblatt", "manuell als 'kein Arbeitsblatt' markiert")
        return {"ok": True}

    def _name_ok(s: str) -> str:
        s = s.strip()
        if not s or s in (".", "..") or "/" in s or "\\" in s or s.startswith("."):
            raise HTTPException(400, f"ungültiger Name: {s!r}")
        return s

    @app.post("/api/upload")
    def api_upload(files: list[UploadFile] = File(...), lehrjahr: str = Form(...), fach: str = Form(...),
                   ordner: str = Form(""), auto: bool = Form(True)):
        lj = _name_ok(lehrjahr)
        if not (L.root() / lj).is_dir():
            raise HTTPException(400, f"Lehrjahr {lj!r} existiert nicht")
        fach_p = L.root() / lj / _name_ok(fach)
        target = fach_p
        for part in [x for x in ordner.replace("\\", "/").split("/") if x.strip()]:
            target = target / _name_ok(part)
        if C.ORIGINALE in target.relative_to(L.root()).parts:
            raise HTTPException(400, "Bitte nicht direkt in Originale/ hochladen")
        target.mkdir(parents=True, exist_ok=True)
        (fach_p / C.ORIGINALE).mkdir(exist_ok=True)
        out = []
        for f in files:
            name = Path(f.filename or "datei").name
            if not name or name.startswith("."):
                raise HTTPException(400, "ungültiger Dateiname")
            dest = L.unique(target / name)
            size = 0
            with open(dest, "wb") as fh:
                while chunk := f.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        fh.close(); dest.unlink()
                        raise HTTPException(413, f"{name} ist zu groß (max. 150 MB)")
                    fh.write(chunk)
            suf = dest.suffix.lower()
            entry = {"rel": L.rel(dest)}
            if auto and suf in C.FILLABLE | C.CONVERTIBLE | C.ARCHIVES:
                entry["job"] = worker.submit(dest).to_dict()
            else:
                L.State().set(L.rel(dest), "bestand", "hochgeladen ohne automatisches Ausfüllen")
            out.append(entry)
        return {"files": out}

    return app
