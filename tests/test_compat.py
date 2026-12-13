"""Bestehende Daten (Format wie auf dem Server, Stand 10.12.2026) müssen ohne Handarbeit weiter funktionieren.

Die Dateien werden hier als fester Text geschrieben, nicht über die Akari-Funktionen – so fällt jede
Formatänderung auf, die alte Daten nicht mehr lesen kann.
"""
import hashlib
import json

from fastapi.testclient import TestClient

from akari import config as C
from test_akari import make_sheet


def _scrypt(pw: str, salt: bytes) -> str:
    return hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


def test_alte_daten_laden(tmp_path, monkeypatch):
    root = (tmp_path / "ablagen" / "lukas").resolve()
    make_sheet(root / "Ethik" / "02_RAF" / "01_RAF_Skript_mit_Fragen_ausgefuellt.pdf")
    make_sheet(root / "Ethik" / "Originale" / "02_RAF" / "01_RAF_Skript_mit_Fragen.pdf")
    make_sheet(root / "Deutsch" / "01_Lyrik" / "01_Gedicht.pdf")
    (root / ".akari").mkdir()
    (root / ".akari" / "state.json").write_text(json.dumps({
        "files": {
            "Ethik/02_RAF/01_RAF_Skript_mit_Fragen_ausgefuellt.pdf": {
                "status": "ausgefuellt", "note": "Aufgabe 9 selbst zeichnen", "ts": "2026-12-10 22:09",
                "art": "arbeitsblatt", "kosten": "Abo",
                "original": "Ethik/Originale/02_RAF/01_RAF_Skript_mit_Fragen.pdf"},
            "Deutsch/01_Lyrik/01_Gedicht.pdf": {
                "status": "einsortiert", "note": "über das Drop-Fenster abgelegt", "ts": "2026-12-10 22:02",
                "art": "skript"},
        },
        "themen": {},
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    data = tmp_path / "akari-data"
    data.mkdir(exist_ok=True)
    salt = bytes.fromhex("00112233445566778899aabbccddeeff")
    (data / "users.json").write_text(json.dumps({"users": {"lukas": {
        "pw": _scrypt("akari-alt-1", salt), "salt": salt.hex(), "root": str(root), "admin": True,
        "anzeigename": "Lukas", "erstellt": "2026-12-10 21:21"}}}, indent=1), encoding="utf-8")
    (data / "settings.json").write_text('{\n "backend": "abo"\n}', encoding="utf-8")
    (data / "claude.json").write_text(json.dumps({"oauth_token": "sk-ant-oat01-" + "x" * 40,
                                                  "oauth_seit": "2026-12-10 21:51"}), encoding="utf-8")
    monkeypatch.setattr(C, "ROOT", root)
    monkeypatch.setattr(C, "BACKEND", "")

    from akari.web import create_app
    with TestClient(create_app(watch=False)) as c:
        r = c.post("/login", data={"name": "lukas", "passwort": "akari-alt-1"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert c.get("/api/me").json()["anzeigename"] == "Lukas"
        tree = c.get("/api/tree").json()
        faecher = {f["name"]: f for f in tree["faecher"]}
        assert set(faecher) == {"Deutsch", "Ethik"}
        blatt = faecher["Ethik"]["themen"][0]["dateien"][0]
        assert blatt["filled"] == "Ethik/02_RAF/01_RAF_Skript_mit_Fragen_ausgefuellt.pdf"
        assert blatt["status"] == "ausgefuellt" and blatt["art"] == "arbeitsblatt"
        assert faecher["Deutsch"]["themen"][0]["dateien"][0]["art"] == "skript"
        assert c.get("/api/settings").json()["backend"] == "abo"
        assert c.get("/api/claude").json()["abo_token"] is True
        v = c.get("/api/view", params={"rel": blatt["filled"]}).json()
        assert v["original"] == "Ethik/Originale/02_RAF/01_RAF_Skript_mit_Fragen.pdf"
