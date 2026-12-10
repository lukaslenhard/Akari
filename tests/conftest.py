import pytest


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
    """Konten, Einstellungen und Hotaru-Palette nie aus dem echten System lesen/schreiben."""
    from akari import config as C
    from akari import library as L
    monkeypatch.setattr(C, "DATA", tmp_path / "akari-data")
    monkeypatch.setattr(C, "PALETTE", tmp_path / "palette.json")
    L.State.reset()
    yield
    L.State.reset()
