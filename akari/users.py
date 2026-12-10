"""Konten: jede Person (Schülerin/Schüler) meldet sich an und hat ihre eigene Ablage.

Gespeichert in der Datenbank (Tabelle users, Passwörter nur als scrypt-Hash); ein zufälliger
Sitzungsschlüssel liegt in <AKARI_DATA>/secret.key. Sitzungen sind signierte Cookies; ändert sich das
Passwort, werden alte Sitzungen ungültig.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import config as C

_lock = threading.RLock()
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")
MIN_PW = 8


@dataclass
class User:
    name: str
    root: Path
    admin: bool
    anzeigename: str


def _row(name: str) -> dict | None:
    from sqlalchemy import select
    from . import db
    with db.engine().connect() as c:
        r = c.execute(select(db.users).where(db.users.c.name == name)).mappings().first()
    return dict(r) if r else None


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


def _to_user(u: dict) -> User:
    return User(name=u["name"], root=Path(u["root"]), admin=bool(u["admin"]), anzeigename=u["anzeigename"] or u["name"])


def default_root(name: str) -> Path:
    return C.DATA / "ablagen" / name


def check_name(name: str) -> str:
    name = name.strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("Benutzername: 2–32 Zeichen, nur a–z, 0–9, Punkt, Unterstrich, Bindestrich")
    return name


def check_pw(pw: str):
    if len(pw) < MIN_PW:
        raise ValueError(f"Passwort: mindestens {MIN_PW} Zeichen")


def all_users() -> list[User]:
    from sqlalchemy import select
    from . import db
    with db.engine().connect() as c:
        return [_to_user(dict(r)) for r in c.execute(select(db.users).order_by(db.users.c.name)).mappings()]


def get(name: str) -> User | None:
    u = _row(name)
    return _to_user(u) if u else None


def exists_any() -> bool:
    from sqlalchemy import select
    from . import db
    with db.engine().connect() as c:
        return c.execute(select(db.users.c.name).limit(1)).first() is not None


def create(name: str, pw: str, admin: bool = False, root: Path | None = None, anzeigename: str = "") -> User:
    from sqlalchemy import select
    from . import db
    name = check_name(name)
    check_pw(pw)
    root = Path(root).expanduser().resolve() if root else default_root(name)
    salt = secrets.token_bytes(16)
    with _lock, db.engine().begin() as c:
        if c.execute(select(db.users.c.name).where(db.users.c.name == name)).first():
            raise ValueError(f"„{name}“ gibt es schon")
        if c.execute(select(db.users.c.name).where(db.users.c.root == str(root))).first():
            raise ValueError("Diese Ablage gehört schon einem anderen Konto")
        c.execute(db.users.insert().values(name=name, pw=_hash(pw, salt), salt=salt.hex(), root=str(root), admin=admin,
                                           anzeigename=anzeigename.strip() or name, erstellt=time.strftime("%Y-%m-%d %H:%M")))
    root.mkdir(parents=True, exist_ok=True)
    return get(name)


def delete(name: str):
    """Konto löschen – die Dateien der Ablage bleiben liegen."""
    from sqlalchemy import func, select
    from . import db
    with _lock, db.engine().begin() as c:
        u = c.execute(select(db.users).where(db.users.c.name == name)).mappings().first()
        if not u:
            raise ValueError("unbekanntes Konto")
        admins = c.execute(select(func.count()).select_from(db.users).where(db.users.c.admin.is_(True))).scalar()
        if u["admin"] and admins == 1:
            raise ValueError("Das letzte Admin-Konto kann nicht gelöscht werden")
        c.execute(db.users.delete().where(db.users.c.name == name))


def set_password(name: str, pw: str):
    from . import db
    check_pw(pw)
    salt = secrets.token_bytes(16)
    with _lock, db.engine().begin() as c:
        c.execute(db.users.update().where(db.users.c.name == name).values(pw=_hash(pw, salt), salt=salt.hex()))


def verify(name: str, pw: str) -> User | None:
    u = _row(name.strip().lower())
    if not u:
        _hash(pw, b"0" * 16)  # gleiche Rechenzeit, egal ob es das Konto gibt
        return None
    if hmac.compare_digest(_hash(pw, bytes.fromhex(u["salt"])), u["pw"]):
        return _to_user(u)
    return None


# ---------------------------------------------------------------- Sitzungen

def _sig(name: str, exp: int, pwhash: str) -> str:
    msg = f"{name}|{exp}|{pwhash[:16]}".encode()
    return base64.urlsafe_b64encode(hmac.new(_secret(), msg, hashlib.sha256).digest()).decode().rstrip("=")


def make_session(user: User) -> str:
    exp = int(time.time()) + C.SESSION_DAYS * 86400
    pwhash = _row(user.name)["pw"]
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
    u = _row(name)
    if not u or not hmac.compare_digest(sig, _sig(name, exp, u["pw"])):
        return None
    return _to_user(u)
