"""Hauptseite mit CSS/JS sowie Hotaru-Design (Farben und Logo)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from .. import config as C
from .common import STATIC

router = APIRouter()

# Hotaru-Palette (Stand bei der Einrichtung) – falls ~/.cache/hotaru/palette.json fehlt
DEFAULT_PALETTE = {"base": "0b0e13", "mantle": "191c20", "surface": "272a2f", "overlay": "32353a", "text": "e1e2e8",
                   "subtext": "8d9199", "ember": "a1c9fd", "gold": "c8e0ff", "sand": "bbc7db", "rose": "d7bde4",
                   "red": "d05a69", "sage": "90b07a", "ash": "5f6369", "bronze": "657e9f", "app_glass": 0.78}
NO_CACHE = {"Cache-Control": "no-cache"}


def palette() -> dict:
    try:
        p = json.loads(C.PALETTE.read_text(encoding="utf-8"))
        return DEFAULT_PALETTE | {k: v for k, v in p.items() if isinstance(v, (str, int, float))}
    except (OSError, ValueError):
        return dict(DEFAULT_PALETTE)


def _hex(v) -> str:
    v = str(v).lstrip("#")
    return "#" + v if re.fullmatch(r"[0-9a-fA-F]{6}", v) else "#888888"


@router.get("/", response_class=HTMLResponse)
def index():
    return (STATIC / "index.html").read_text(encoding="utf-8")


@router.get("/app.css")
def app_css():
    return FileResponse(STATIC / "app.css", media_type="text/css", headers=NO_CACHE)


@router.get("/app.js")
def app_js():
    return FileResponse(STATIC / "app.js", media_type="text/javascript", headers=NO_CACHE)


@router.get("/seiten.js")
def seiten_js():
    return FileResponse(STATIC / "seiten.js", media_type="text/javascript", headers=NO_CACHE)


@router.get("/theme.css")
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
    return Response(css, media_type="text/css", headers=NO_CACHE)


@router.get("/logo.svg")
def logo():
    tpl = Path("~/.config/hotaru/templates/logo.svg").expanduser()
    src = tpl if tpl.exists() else STATIC / "logo.svg"
    svg = "\n".join(l for l in src.read_text(encoding="utf-8").splitlines() if not l.startswith("#tpl"))
    p = palette()
    svg = re.sub(r"\{\{(\w+)\}\}", lambda m: _hex(p.get(m.group(1), "888888")).lstrip("#"), svg)
    return Response(svg, media_type="image/svg+xml", headers=NO_CACHE)


@router.get("/favicon.ico")
def favicon():
    return RedirectResponse("/logo.svg")
