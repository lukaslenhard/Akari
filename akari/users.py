"""Konten: jede Person (Schülerin/Schüler) meldet sich an und hat ihre eigene Ablage.

Gespeichert in <AKARI_DATA>/users.json (Passwörter nur als scrypt-Hash) und ein zufälliger
Sitzungsschlüssel in <AKARI_DATA>/secret.key. Sitzungen sind signierte Cookies; ändert sich das
Passwort, werden alte Sitzungen ungültig.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import config as C
from .jsonio import read_json, write_json

_lock = threading.RLock()
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")
MIN_PW = 8


@dataclass
class User:
    name: str
    root: Path
    admin: bool
    anzeigename: str


def _file() -> Path:
    return C.DATA / "users.json"


def _load() -> dict:
    return read_json(_file(), {"users": {}})


def _save(data: dict):
    C.DATA.mkdir(parents=True, exist_ok=True)
    os.chmod(C.DATA, 0o700)
    write_json(_file(), data)


def _secret() -> bytes:
    f = C.DATA / "secret.key"
    with _lock:
        if not f.exists():
            C.DATA.mkdir(parents=True, exist_ok=True)
            f.write_bytes(secrets.token_bytes(32))
            os.chmod(f, 0o600)
        return f.read_bytes()


def _hash(pw: str, salt: bytes) -> str:
    return hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


def _to_user(name: str, u: dict) -> User:
    return User(name=name, root=Path(u["root"]), admin=bool(u.get("admin")), anzeigename=u.get("anzeigename") or name)


def default_root(name: str) -> Path:
    base = Path(C.ABLAGEN).expanduser() if C.ABLAGEN else C.DATA / "ablagen"
    return base / name


def _free_root(name: str) -> Path:
    """Eigener Ordner für ein neues Konto – nie die liegengebliebene Ablage eines gelöschten Kontos."""
    base = default_root(name)
    root, n = base, 1
    while root.exists() and any(root.iterdir()):
        n += 1
        root = base.with_name(f"{base.name}-{n}")
    return root


def check_name(name: str) -> str:
    name = name.strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("Benutzername: 2–32 Zeichen, nur a–z, 0–9, Punkt, Unterstrich, Bindestrich")
    return name


def check_pw(pw: str):
    if len(pw) < MIN_PW:
        raise ValueError(f"Passwort: mindestens {MIN_PW} Zeichen")


def all_users() -> list[User]:
    return [_to_user(n, u) for n, u in sorted(_load()["users"].items())]


def get(name: str) -> User | None:
    u = _load()["users"].get(name)
    return _to_user(name, u) if u else None


def exists_any() -> bool:
    return bool(_load()["users"])


def create(name: str, pw: str, admin: bool = False, root: Path | None = None, anzeigename: str = "") -> User:
    name = check_name(name)
    check_pw(pw)
    with _lock:
        data = _load()
        if name in data["users"]:
            raise ValueError(f"„{name}“ gibt es schon")
        root = Path(root).expanduser().resolve() if root else _free_root(name)
        if any(Path(u["root"]) == root for u in data["users"].values()):
            raise ValueError("Diese Ablage gehört schon einem anderen Konto")
        root.mkdir(parents=True, exist_ok=True)
        salt = secrets.token_bytes(16)
        data["users"][name] = {"pw": _hash(pw, salt), "salt": salt.hex(), "root": str(root), "admin": admin,
                               "anzeigename": anzeigename.strip() or name, "erstellt": time.strftime("%Y-%m-%d %H:%M")}
        _save(data)
    return get(name)


def delete(name: str):
    """Konto löschen – die Dateien der Ablage bleiben liegen."""
    with _lock:
        data = _load()
        if name not in data["users"]:
            raise ValueError("unbekanntes Konto")
        if data["users"][name].get("admin") and sum(1 for u in data["users"].values() if u.get("admin")) == 1:
            raise ValueError("Das letzte Admin-Konto kann nicht gelöscht werden")
        del data["users"][name]
        _save(data)


def set_password(name: str, pw: str):
    check_pw(pw)
    with _lock:
        data = _load()
        u = data["users"][name]
        salt = secrets.token_bytes(16)
        u["pw"], u["salt"] = _hash(pw, salt), salt.hex()
        _save(data)


def verify(name: str, pw: str) -> User | None:
    name = name.strip().lower()
    u = _load()["users"].get(name)
    if not u:
        _hash(pw, b"0" * 16)  # gleiche Rechenzeit, egal ob es das Konto gibt
        return None
    if hmac.compare_digest(_hash(pw, bytes.fromhex(u["salt"])), u["pw"]):
        return _to_user(name, u)
    return None


# ---------------------------------------------------------------- Sitzungen

def _sig(name: str, exp: int, pwhash: str) -> str:
    msg = f"{name}|{exp}|{pwhash[:16]}".encode()
    return base64.urlsafe_b64encode(hmac.new(_secret(), msg, hashlib.sha256).digest()).decode().rstrip("=")


def make_session(user: User) -> str:
    exp = int(time.time()) + C.SESSION_DAYS * 86400
    pwhash = _load()["users"][user.name]["pw"]
    return f"{user.name}.{exp}.{_sig(user.name, exp, pwhash)}"


def check_session(token: str | None) -> User | None:
    if not token or token.count(".") < 2:
        return None
    name, exp_s, sig = token.rsplit(".", 2)
    try:
        exp = int(exp_s)
    except ValueError:
        return None
    if exp < time.time():
        return None
    u = _load()["users"].get(name)
    if not u or not hmac.compare_digest(sig, _sig(name, exp, u["pw"])):
        return None
    return _to_user(name, u)
