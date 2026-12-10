"""Datenbank: PostgreSQL (über SQLAlchemy + psycopg) – eine Datenbank für das ganze Projekt.

Verbindung über AKARI_DATABASE_URL, z. B. postgresql+psycopg://akari:geheim@localhost:5432/akari
(docker-compose.yml startet eine passende Datenbank).

Tabellen
  users         Konten (Passwort nur als scrypt-Hash)
  ablagen       eine Zeile pro Ablage-Ordner (root) – Einstellungen wie „ausgenommen“, ob eingerichtet
  dateien       Status, Art, Kosten, Original … jeder Datei (Schlüssel: Ablage + relativer Pfad)
  themen        Angaben zu Themenordnern (Lehrjahr)
  eingang       hochgeladene Dateien im Drop-Fenster, die noch auf Bestätigung warten
  einstellungen globale Einstellungen (z. B. Ausfüll-Backend)
  meta          Schema-Version

Die Dateien selbst bleiben im Dateisystem – die Datenbank enthält nur Verwaltungsdaten.
Alte JSON-Dateien (users.json, settings.json, .akari/state.json …) werden beim ersten Zugriff übernommen.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from sqlalchemy import (Boolean, Column, ForeignKey, Integer, MetaData, String, Table, Text, create_engine, select)
from sqlalchemy.dialects.postgresql import JSONB as JSON
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from . import config as C

SCHEMA_VERSION = 1
metadata = MetaData()

users = Table(
    "users", metadata,
    Column("name", String(32), primary_key=True),
    Column("pw", String(128), nullable=False),
    Column("salt", String(64), nullable=False),
    Column("root", Text, nullable=False, unique=True),
    Column("admin", Boolean, nullable=False, default=False),
    Column("anzeigename", String(100), nullable=False, default=""),
    Column("erstellt", String(20), nullable=False, default=""),
)

ablagen = Table(
    "ablagen", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("root", Text, nullable=False, unique=True),
    Column("eingerichtet", Boolean, nullable=False, default=False),
    Column("settings", JSON, nullable=False, default=dict),
)

dateien = Table(
    "dateien", metadata,
    Column("ablage_id", Integer, ForeignKey("ablagen.id", ondelete="CASCADE"), primary_key=True),
    Column("rel", Text, primary_key=True),
    Column("status", String(32), nullable=False),
    Column("art", String(16)),
    Column("note", Text),
    Column("ts", String(20)),
    Column("kosten", String(32)),
    Column("original", Text),
    Column("extra", JSON),
)

themen = Table(
    "themen", metadata,
    Column("ablage_id", Integer, ForeignKey("ablagen.id", ondelete="CASCADE"), primary_key=True),
    Column("rel", Text, primary_key=True),
    Column("lehrjahr", Integer),
    Column("extra", JSON),
)

eingang = Table(
    "eingang", metadata,
    Column("id", String(12), primary_key=True),
    Column("ablage_id", Integer, ForeignKey("ablagen.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("name", Text, nullable=False),
    Column("datei", Text, nullable=False),
    Column("ordner", Boolean, nullable=False, default=False),
    Column("status", String(16), nullable=False),
    Column("vorschlag", JSON),
    Column("fehler", Text),
    Column("erstellt", String(20), nullable=False),
    Column("viewable", Boolean, nullable=False, default=False),
    Column("fillable", Boolean, nullable=False, default=False),
)

einstellungen = Table(
    "einstellungen", metadata,
    Column("key", String(64), primary_key=True),
    Column("value", JSON),
)

meta = Table(
    "meta", metadata,
    Column("key", String(64), primary_key=True),
    Column("value", Text),
)

_engines: dict[str, Engine] = {}
_lock = threading.RLock()


class DatabaseNotConfigured(RuntimeError):
    pass


def url() -> str:
    u = C.DATABASE_URL.strip()
    if not u:
        raise DatabaseNotConfigured(
            "AKARI_DATABASE_URL fehlt – Akari braucht eine PostgreSQL-Datenbank, z. B.\n"
            "  AKARI_DATABASE_URL=postgresql+psycopg://akari:PASSWORT@localhost:5432/akari\n"
            "(docker compose up -d db startet eine).")
    if u.startswith("postgres://"):
        u = "postgresql+psycopg://" + u[len("postgres://"):]
    elif u.startswith("postgresql://"):
        u = "postgresql+psycopg://" + u[len("postgresql://"):]
    if not u.startswith("postgresql+psycopg://"):
        raise DatabaseNotConfigured("AKARI_DATABASE_URL muss eine PostgreSQL-Adresse sein (postgresql://…)")
    return u


def safe_url() -> str:
    """URL ohne Passwort – für Logs und `akari db`."""
    from sqlalchemy.engine import make_url
    return make_url(url()).render_as_string(hide_password=True)


def engine() -> Engine:
    u = url()
    with _lock:
        eng = _engines.get(u)
        if eng is None:
            eng = create_engine(u, pool_pre_ping=True, pool_size=5, max_overflow=10)
            metadata.create_all(eng)
            with eng.begin() as con:
                if con.execute(select(meta.c.value).where(meta.c.key == "schema")).scalar() is None:
                    con.execute(meta.insert().values(key="schema", value=str(SCHEMA_VERSION)))
            _engines[u] = eng
            _import_global(eng)
        return eng


def dispose_all():
    with _lock:
        for e in _engines.values():
            e.dispose()
        _engines.clear()


def upsert(con, table: Table, rows: dict | list[dict], keys: list[str]):
    """INSERT … ON CONFLICT (keys) DO UPDATE – sicher bei gleichzeitigen Schreibzugriffen."""
    rows = [rows] if isinstance(rows, dict) else rows
    if not rows:
        return
    stmt = pg_insert(table).values(rows)
    cols = [c for c in rows[0] if c not in keys]
    stmt = stmt.on_conflict_do_update(index_elements=keys, set_={c: stmt.excluded[c] for c in cols}) if cols \
        else stmt.on_conflict_do_nothing(index_elements=keys)
    con.execute(stmt)


# ---------------------------------------------------------------- Ablagen

def ablage_id(root: Path) -> int:
    """ID der Ablage (legt sie an und übernimmt ggf. alte JSON-Daten)."""
    r = str(Path(root).resolve())
    with engine().begin() as c:
        aid = c.execute(select(ablagen.c.id).where(ablagen.c.root == r)).scalar()
        if aid is None:
            c.execute(pg_insert(ablagen).values(root=r, eingerichtet=False, settings={})
                      .on_conflict_do_nothing(index_elements=["root"]))
            aid = c.execute(select(ablagen.c.id).where(ablagen.c.root == r)).scalar()
    _import_ablage(Path(r), aid)  # nur falls noch alte JSON-Dateien liegen (auch später, z. B. nach .schulablage → .akari)
    return aid


def ablage_row(aid: int) -> dict:
    with engine().connect() as c:
        return dict(c.execute(select(ablagen).where(ablagen.c.id == aid)).mappings().one())


def update_ablage(aid: int, **values):
    with engine().begin() as c:
        c.execute(ablagen.update().where(ablagen.c.id == aid).values(**values))


# ---------------------------------------------------------------- Übernahme alter JSON-Dateien

def _done(f: Path):
    f.rename(f.with_name(f.name + ".importiert"))


def _import_global(eng: Engine):
    uf = C.DATA / "users.json"
    if uf.exists():
        data = json.loads(uf.read_text(encoding="utf-8")).get("users", {})
        with eng.begin() as c:
            if not c.execute(select(users.c.name).limit(1)).first():
                for name, u in data.items():
                    c.execute(users.insert().values(name=name, pw=u["pw"], salt=u["salt"], root=u["root"],
                                                    admin=bool(u.get("admin")), anzeigename=u.get("anzeigename") or name,
                                                    erstellt=u.get("erstellt", "")))
        _done(uf)
    sf = C.DATA / "settings.json"
    if sf.exists():
        data = json.loads(sf.read_text(encoding="utf-8"))
        with eng.begin() as c:
            for k, v in data.items():
                c.execute(pg_insert(einstellungen).values(key=k, value=v).on_conflict_do_nothing(index_elements=["key"]))
        _done(sf)


_FILE_COLS = {"status", "art", "note", "ts", "kosten", "original"}


def file_row(aid: int, rel: str, entry: dict) -> dict:
    extra = {k: v for k, v in entry.items() if k not in _FILE_COLS}
    return {"ablage_id": aid, "rel": rel, **{k: entry.get(k) for k in _FILE_COLS}, "extra": extra or None}


def file_entry(row) -> dict:
    d = {k: row[k] for k in ("status", "note", "ts", "kosten", "original", "art") if row[k] is not None}
    if row["extra"]:
        d.update(row["extra"])
    return d


def _import_ablage(root: Path, aid: int):
    sd = root / C.STATE_DIRNAME
    st = sd / "state.json"
    if st.exists():
        data = json.loads(st.read_text(encoding="utf-8"))
        with engine().begin() as c:
            rows = [file_row(aid, r, e) for r, e in data.get("files", {}).items() if e.get("status")]
            for i in range(0, len(rows), 500):
                upsert(c, dateien, rows[i:i + 500], ["ablage_id", "rel"])
            trows = [{"ablage_id": aid, "rel": r, "lehrjahr": t.get("lehrjahr"),
                      "extra": {k: v for k, v in t.items() if k != "lehrjahr"} or None}
                     for r, t in data.get("themen", {}).items()]
            upsert(c, themen, trows, ["ablage_id", "rel"])
            c.execute(ablagen.update().where(ablagen.c.id == aid).values(eingerichtet=True))
        _done(st)
    af = sd / "ablage.json"
    if af.exists():
        update_ablage(aid, settings=json.loads(af.read_text(encoding="utf-8")))
        _done(af)
    neu = sd / "neu"
    if neu.is_dir():
        with engine().begin() as c:
            for d in sorted(neu.iterdir()):
                mf = d / "meta.json"
                if not mf.exists():
                    continue
                m = json.loads(mf.read_text(encoding="utf-8"))
                upsert(c, eingang, dict(
                    id=m["id"], ablage_id=aid, name=m["name"], datei=m["datei"], ordner=bool(m.get("ordner")),
                    status=m["status"], vorschlag=m.get("vorschlag"), fehler=m.get("fehler"), erstellt=m.get("erstellt", ""),
                    viewable=bool(m.get("viewable")), fillable=bool(m.get("fillable"))), ["id"])
                mf.unlink()


# ---------------------------------------------------------------- Einstellungen

def get_setting(key: str, default=None):
    with engine().connect() as c:
        v = c.execute(select(einstellungen.c.value).where(einstellungen.c.key == key)).first()
        return default if v is None else v[0]


def set_setting(key: str, value):
    with engine().begin() as c:
        upsert(c, einstellungen, {"key": key, "value": value}, ["key"])


def status() -> dict:
    from sqlalchemy import func
    with engine().connect() as c:
        counts = {t.name: c.execute(select(func.count()).select_from(t)).scalar() for t in (users, ablagen, dateien, themen, eingang)}
        version = c.execute(select(meta.c.value).where(meta.c.key == "schema")).scalar()
    return {"url": safe_url(), "schema": version, "zeilen": counts}
