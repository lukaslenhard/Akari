import os

import pytest

TEST_DB = os.environ.get("AKARI_TEST_DATABASE_URL", "")
os.environ["AKARI_ENV_FILE"] = os.devnull  # nie die echte ~/.config/akari.env laden


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """Tests dürfen nie echte Backends aufrufen: Claude Code auf ungültigen Pfad, API-Client blockiert."""
    from akari import config as C
    from akari import claude_fill

    def blocked(*a, **k):
        raise RuntimeError("Test wollte die echte Claude API aufrufen")
    monkeypatch.setattr(C, "CLAUDE_BIN", "/nonexistent/claude")
    monkeypatch.setattr(claude_fill.anthropic, "Anthropic", blocked)


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Eigene, vor jedem Test geleerte PostgreSQL-Testdatenbank; Konten-Daten und Hotaru-Palette nie aus dem echten System.

    Start z. B.:  docker compose up -d db  &&  docker compose exec db createdb -U akari akari_test
                  AKARI_TEST_DATABASE_URL=postgresql://akari:PASSWORT@localhost:5432/akari_test pytest"""
    if not TEST_DB:
        pytest.skip("AKARI_TEST_DATABASE_URL nicht gesetzt (PostgreSQL-Testdatenbank)")
    from sqlalchemy.engine import make_url
    if "test" not in (make_url(TEST_DB).database or ""):
        pytest.exit("AKARI_TEST_DATABASE_URL muss auf eine Datenbank mit „test“ im Namen zeigen – sie wird geleert!")
    from akari import config as C
    from akari import db
    from akari import library as L
    monkeypatch.setattr(C, "DATA", tmp_path / "akari-data")
    monkeypatch.setattr(C, "PALETTE", tmp_path / "palette.json")
    monkeypatch.setattr(C, "DATABASE_URL", TEST_DB)
    db.dispose_all()
    db.metadata.drop_all(db.create_engine(db.url()))
    L.State.reset()
    yield
    L.State.reset()
    db.dispose_all()
