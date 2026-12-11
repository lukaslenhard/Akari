"""Claude-Zugang über die Weboberfläche einrichten (nur Admins).

Abo: `claude setup-token` läuft in einem Pseudo-Terminal. Akari zeigt den Anmeldelink, die Person meldet sich bei
claude.ai an und fügt den angezeigten Code ein; Claude Code gibt ein 1-Jahres-Token aus, das Akari speichert und
beim Ausfüllen als CLAUDE_CODE_OAUTH_TOKEN mitgibt.
API: ein API-Key wird gespeichert und an das Anthropic SDK übergeben.

Beides liegt in DATA/claude.json (nur für den Dienstbenutzer lesbar) und wird nie an den Browser zurückgegeben.
"""
from __future__ import annotations

import json
import os
import re
import select
import shutil
import threading
import time
from pathlib import Path

from . import config as C
from .jsonio import read_json, write_json

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[=>()][0-9A-Za-z]?")
# erst übernehmen, wenn danach ein Leerzeichen/Zeilenende kommt – sonst ist die Ausgabe evtl. noch unvollständig
_URL = re.compile(r"https://claude\.(?:ai|com)/oauth/authorize\?\S+(?=\s)")
_TOKEN = re.compile(r"sk-ant-oat\d*-[A-Za-z0-9_\-]{20,}(?=\s)")


class LoginError(Exception):
    pass


# ------------------------------------------------ gespeicherte Zugangsdaten
def _file() -> Path:
    return C.DATA / "claude.json"


_store_lock = threading.Lock()


def _load() -> dict:
    return read_json(_file())


def _update(**changes):
    """Liest, ändert und schreibt claude.json unter einer Sperre – parallele Änderungen gehen nicht verloren."""
    with _store_lock:
        data = {k: v for k, v in (_load() | changes).items() if v is not None}
        write_json(_file(), data, indent=None)


def oauth_token() -> str | None:
    return _load().get("oauth_token") or None


def api_key() -> str | None:
    return _load().get("api_key") or None


def set_api_key(key: str):
    key = key.strip()
    if not key.startswith("sk-ant-") or len(key) < 30:
        raise LoginError("Das sieht nicht wie ein Claude-API-Key aus (beginnt mit sk-ant-)")
    _update(api_key=key)


def forget(which: str):
    _update(**{{"abo": "oauth_token", "api": "api_key"}[which]: None})


def status() -> dict:
    d = _load()
    return {"abo_token": bool(d.get("oauth_token")), "abo_seit": d.get("oauth_seit"),
            "api_key": bool(d.get("api_key")), "api_key_ende": (d.get("api_key") or "")[-4:] or None,
            "login_laeuft": _session is not None and _session.alive()}


# ------------------------------------------------ Anmeldung über `claude setup-token`
class _Session:
    def __init__(self, exe: str):
        import fcntl, pty, struct, subprocess, termios
        self.buf = ""
        self.lock = threading.Lock()
        master, slave = pty.openpty()
        # breites Terminal, damit Link und Token nicht umbrechen
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 1000, 0, 0))
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_") and k != "CLAUDE_CODE_OAUTH_TOKEN"}
        env.update(TERM="xterm-256color", COLUMNS="1000", LINES="50", BROWSER="true")
        try:
            self.proc = subprocess.Popen([exe, "setup-token"], stdin=slave, stdout=slave, stderr=slave, env=env,
                                         start_new_session=True, close_fds=True)
        finally:
            os.close(slave)
        self.fd, self.started = master, time.time()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            try:
                r, _, _ = select.select([self.fd], [], [], 1)
                if not r:
                    if not self.alive():
                        return
                    continue
                chunk = os.read(self.fd, 65536)
            except OSError:
                return
            if not chunk:
                return
            with self.lock:
                self.buf = (self.buf + chunk.decode(errors="replace"))[-200_000:]

    def text(self) -> str:
        with self.lock:
            raw = self.buf
        raw = re.sub(r"\x1b\[(\d*)C", lambda m: " " * int(m.group(1) or 1), raw)  # Cursor vor = Leerzeichen
        return _ANSI.sub("", raw).replace("\r", "")

    def alive(self) -> bool:
        return self.proc.poll() is None

    def wait_for(self, rx: re.Pattern, timeout: float) -> str | None:
        end = time.time() + timeout
        while time.time() < end:
            m = rx.search(self.text())
            if m:
                return m.group(0)
            if not self.alive():
                m = rx.search(self.text())
                return m.group(0) if m else None
            time.sleep(0.2)
        return None

    def send(self, s: str):
        os.write(self.fd, s.encode())

    def close(self):
        if self.alive():
            self.proc.kill()
        try:
            self.proc.wait(5)
        except Exception:
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass


_session: _Session | None = None
_guard = threading.Lock()


def _claude_exe() -> str:
    exe = C.CLAUDE_BIN or shutil.which("claude")
    if not exe or not Path(exe).exists():
        raise LoginError("Claude Code ist auf diesem Server nicht installiert")
    return exe


def _tail(s: _Session) -> str:
    lines = [l.strip() for l in s.text().splitlines() if l.strip()]
    return (lines[-1] if lines else "keine Ausgabe")[:200]


def start() -> str:
    """Startet `claude setup-token` und gibt den Anmeldelink zurück."""
    global _session
    with _guard:
        if _session:
            _session.close()
        _session = _Session(_claude_exe())
        url = _session.wait_for(_URL, 30)
        if not url:
            msg = _tail(_session)
            _session.close(); _session = None
            raise LoginError(f"Claude Code hat keinen Anmeldelink geliefert ({msg})")
        return url


def finish(code: str) -> None:
    """Gibt den Code von claude.ai an Claude Code weiter und speichert das erhaltene Token."""
    global _session
    code = code.strip()
    if not code:
        raise LoginError("Bitte den Code von claude.ai einfügen")
    with _guard:
        s = _session
        if not s or not s.alive():
            raise LoginError("Die Anmeldung ist abgelaufen – bitte neu starten")
        before = len(s.text())
        s.send(code)
        time.sleep(0.4)
        s.send("\r")
        token = s.wait_for(_TOKEN, 60)
        if not token:
            msg = s.text()[before:].strip().splitlines()
            s.close(); _session = None
            raise LoginError("Anmeldung fehlgeschlagen" + (f": {msg[-1].strip()[:200]}" if msg else ""))
        s.close(); _session = None
    _update(oauth_token=token, oauth_seit=time.strftime("%Y-%m-%d"))


def cancel():
    global _session
    with _guard:
        if _session:
            _session.close()
            _session = None
