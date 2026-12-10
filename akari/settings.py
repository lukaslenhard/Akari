"""Welches Backend füllt aus? auto | abo (Claude Code, Abo) | api (Claude API, extra abgerechnet)."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from . import config as C

CHOICES = ("auto", "abo", "api")


def _file() -> Path:
    return C.DATA / "settings.json"   # gilt für alle Konten (ein Rechner, ein Claude-Zugang)


def load() -> dict:
    f = _file()
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def get_backend() -> str:
    """Reihenfolge: --backend / AKARI_BACKEND, dann Einstellung, dann 'auto'."""
    return C.BACKEND or load().get("backend") or "auto"


def set_backend(value: str):
    if value not in CHOICES:
        raise ValueError(f"unbekannt: {value} (erlaubt: {', '.join(CHOICES)})")
    data = load() | {"backend": value}
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=1), encoding="utf-8")


def abo_available() -> bool:
    if C.CLAUDE_BIN:
        return Path(C.CLAUDE_BIN).exists()
    return shutil.which("claude") is not None


def api_available() -> bool:
    """Grobe Prüfung ohne Netz: API-Key gesetzt oder `ant auth login`-Profil vorhanden (Inhalt wird nicht gelesen)."""
    from . import claude_login
    if claude_login.api_key() or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    cfg = Path(os.environ.get("ANTHROPIC_CONFIG_DIR", Path.home() / ".config" / "anthropic"))
    return any((cfg / "credentials").glob("*.json"))


def abo_logged_in() -> bool:
    """Grobe Prüfung: Token aus der Weboberfläche, CLAUDE_CODE_OAUTH_TOKEN oder eine Claude-Code-Anmeldung."""
    from . import claude_login
    if claude_login.oauth_token() or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return True
    return (Path.home() / ".claude" / ".credentials.json").exists()


def backend_order(mode: str | None = None) -> list[str]:
    mode = mode or get_backend()
    if mode in ("abo", "api"):
        return [mode]
    order = [b for b, ok in (("abo", abo_available()), ("api", api_available())) if ok]
    return order or ["abo"]


def info() -> dict:
    return {"backend": get_backend(), "locked": bool(C.BACKEND), "abo": abo_available(), "abo_login": abo_logged_in(),
            "api": api_available(),
            "reihenfolge": backend_order()}
