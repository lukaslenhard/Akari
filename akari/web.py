"""Web-App (FastAPI): Anmeldung, eigene Ablage pro Konto, Drop-Fenster, Viewer, Aufträge, Hotaru-Farben.

Die Endpunkte liegen nach Bereich in akari/routes/; hier werden App, Lebenszyklus und Anmelde-Middleware gebaut.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from . import library as L
from . import users
from .pipeline import Worker, reset_stuck
from .routes import accounts, auth, claude, files, inbox, pages, planer
from .routes.common import COOKIE, PUBLIC, LoginThrottle
from .watch import Watcher


def create_app(watch: bool = False) -> FastAPI:
    worker = Worker()
    watchers: dict[Path, Watcher] = {}

    def open_root(root: Path):
        """Ablage vorbereiten (Migration, Bestand, hängende Aufträge) und – falls gewünscht – überwachen."""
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
        if watch and root not in watchers:
            w = Watcher(worker, root=root)
            watchers[root] = w
            w.start()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker.start()
        for u in users.all_users():
            open_root(u.root)
        yield

    app = FastAPI(title="Akari", lifespan=lifespan)
    app.state.worker = worker
    app.state.watch = watch
    app.state.open_root = open_root
    app.state.throttle = LoginThrottle()

    # Anmeldung: setzt die Ablage der Person für die Anfrage
    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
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

    for r in (auth, pages, accounts, claude, files, inbox, planer):
        app.include_router(r.router)
    return app
