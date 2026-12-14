"""Fächerliste, Noten, Aufgaben, Startseite und Präsentationen – ohne echte Claude-Aufrufe."""
import json
from types import SimpleNamespace

import pymupdf
import pytest

from akari import library as L
from test_akari import FakeClient, make_sheet, root  # noqa: F401  (root ist eine Fixture)


def _fake(monkeypatch, *payloads):
    from akari import claude_fill, settings
    settings.set_backend("api")
    fake = FakeClient(*payloads)
    monkeypatch.setattr(claude_fill.anthropic, "Anthropic", lambda *a, **k: fake)
    return fake


def _schema(req):
    return req["output_config"]["format"]["schema"]


# ------------------------------------------------------------------ Fächer

def test_faecher_liste_und_umbenennen(root):
    from akari import aufgaben, faecher, noten
    assert faecher.namen() == ["ITS"]                       # vorhandener Ordner wird übernommen, Riedenburg ist ausgenommen
    faecher.anlegen("LF9", "Netzwerke", "#3366cc")
    assert (root / "LF9").is_dir() and faecher.label("LF9") == "LF9 – Netzwerke"
    with pytest.raises(ValueError):
        faecher.anlegen("lf9")
    with pytest.raises(ValueError):
        faecher.anlegen("Eingang")
    with pytest.raises(ValueError):
        faecher.aendern("ITS", farbe="rot")
    faecher.reihenfolge(["LF9", "ITS"])
    assert faecher.namen() == ["LF9", "ITS"]

    L.State().set("ITS/01_OSI/01_Altes_Blatt.pdf", "einsortiert", art="skript")
    n = noten.eintragen({"fach": "ITS", "note": "2-"})
    a = aufgaben.anlegen({"titel": "Lernen", "fach": "ITS", "datei": "ITS/01_OSI/01_Altes_Blatt.pdf"})
    with pytest.raises(ValueError):
        faecher.aendern("ITS", neu="LF9")                      # Ziel gibt es schon
    with pytest.raises(ValueError):
        faecher.aendern("ITS", neu="IT", busy={"ITS/01_OSI/01_Altes_Blatt.pdf"})
    faecher.aendern("ITS", neu="IT-Systeme", titel="IT-Systeme")
    assert (root / "IT_Systeme/01_OSI/01_Altes_Blatt.pdf").exists() and not (root / "ITS").exists()
    assert L.State().get("IT_Systeme/01_OSI/01_Altes_Blatt.pdf")["art"] == "skript"
    assert noten.uebersicht()["noten"][0]["fach"] == "IT_Systeme" and n["wert"] == 2.3
    b = next(x for x in aufgaben.alle() if x["id"] == a["id"])
    assert b["fach"] == "IT_Systeme" and b["datei"] == "IT_Systeme/01_OSI/01_Altes_Blatt.pdf"
    assert faecher.namen() == ["LF9", "IT_Systeme"]            # Reihenfolge bleibt

    with pytest.raises(ValueError):
        faecher.entfernen("IT_Systeme")                        # nicht leer
    faecher.entfernen("LF9")
    assert not (root / "LF9").exists() and faecher.namen() == ["IT_Systeme"]
    tree = faecher.annotate(L.tree(L.State()))
    assert tree[0]["titel"] == "IT-Systeme"


def test_claude_waehlt_nur_aus_der_liste(root, monkeypatch):
    from akari import faecher, organize
    faecher.anlegen("LF9", "Netzwerke")
    p = root / "Eingang" / "neu.pdf"
    make_sheet(p, "VLAN Aufgabe")
    fake = _fake(monkeypatch, {"fach": "LF9", "thema": "VLAN", "thema_ist_neu": True, "art": "arbeitsblatt",
                               "titel": "VLAN", "begruendung": "passt"})
    v = organize.vorschlagen(p, log=print)
    sch = _schema(fake.requests[0])
    assert sch["properties"]["fach"]["enum"] == ["ITS", "LF9"]
    prompt = fake.requests[0]["messages"][0]["content"]
    assert "LF9 – Netzwerke" in prompt and "KEINE weiteren Fächer" in prompt
    assert v["fach"] == "LF9" and not v["fach_neu"]


def test_fach_neu_einordnen_und_aufloesen(root, monkeypatch):
    from akari import faecher, organize
    faecher.anlegen("LF9", "Netzwerke")
    make_sheet(root / "ITS/01_OSI/02_VLAN_Blatt.pdf", "VLAN Konfiguration")

    def antwort(*faecher_):
        return {"dateien": [{"nr": i, "fach": f, "thema": "VLAN" if f == "LF9" else "01_OSI", "thema_ist_neu": f == "LF9",
                             "art": "arbeitsblatt", "titel": t, "begruendung": "x"}
                            for i, (f, t) in enumerate(faecher_, 1)]}
    fake = _fake(monkeypatch, antwort(("ITS", "Altes Blatt"), ("LF9", "VLAN Blatt")))
    r = organize.neu_einordnen(root / "ITS", log=print)
    assert r == {"geprueft": 2, "verschoben": 1}
    assert (root / "ITS/01_OSI/01_Altes_Blatt.pdf").exists()    # passt → bleibt unverändert
    assert list((root / "LF9").rglob("*VLAN_Blatt.pdf"))
    assert "Behalte Fach und Thema" in fake.requests[0]["messages"][0]["content"]

    # Auflösen: alles wandert, danach ist das Fach weg – Claude darf ITS nicht mehr wählen
    fake = _fake(monkeypatch, antwort(("LF9", "Altes Blatt")))
    organize.neu_einordnen(root / "ITS", entfernen=True, log=print)
    assert _schema(fake.requests[0])["properties"]["dateien"]["items"]["properties"]["fach"]["enum"] == ["LF9"]
    assert not (root / "ITS").exists() and faecher.namen() == ["LF9"]
    assert len(list((root / "LF9").rglob("*.pdf"))) == 2
    with pytest.raises(ValueError):
        organize.neu_einordnen(root / "LF9", entfernen=True, log=print)   # kein anderes Fach mehr


# ------------------------------------------------------------------ Noten

def test_noten_parse_und_schnitt(root):
    from akari import noten
    assert [noten.parse(x) for x in ("1", "2+", "2-", "2,5", " 3 ", "1+")] == [1.0, 1.7, 2.3, 2.5, 3.0, 1.0]
    for bad in ("7", "0", "gut", "6+-"):
        with pytest.raises(ValueError):
            noten.parse(bad)
    noten.eintragen({"fach": "ITS", "note": "1", "art": "schulaufgabe", "datum": "2026-10-01"})   # Gewicht 2
    noten.eintragen({"fach": "ITS", "note": "4", "art": "muendlich", "datum": "2026-10-02"})      # Gewicht 1
    x = noten.eintragen({"fach": "LF9", "note": "3", "art": "ex"})
    u = noten.uebersicht()
    assert u["schnitt"] == {"ITS": 2.0, "LF9": 3.0} and u["gesamt"] == 2.5
    noten.aendern(x["id"], {"note": "2"})
    assert noten.uebersicht()["schnitt"]["LF9"] == 2.0
    with pytest.raises(ValueError):
        noten.eintragen({"fach": "ITS", "note": "2", "art": "gibtsnicht"})
    with pytest.raises(ValueError):
        noten.arten_setzen([{"id": "schulaufgabe", "name": "SA", "gewicht": 3}])   # „ex“ und „mündlich“ noch benutzt
    arten = noten.arten_setzen([{"id": "schulaufgabe", "name": "SA", "gewicht": "3"}, {"id": "ex", "name": "Ex", "gewicht": 1},
                                {"id": "muendlich", "name": "Mündlich", "gewicht": 1}, {"name": "Projekt", "gewicht": "1,5"}])
    assert arten[-1] == {"id": "projekt", "name": "Projekt", "gewicht": 1.5}
    assert noten.uebersicht()["schnitt"]["ITS"] == 1.75                           # (3·1 + 1·4) / 4
    noten.loeschen(x["id"])
    with pytest.raises(KeyError):
        noten.loeschen(x["id"])


# ------------------------------------------------------------------ Aufgaben

def test_aufgaben(root):
    from akari import aufgaben
    a = aufgaben.anlegen({"titel": "Referat", "faellig": "2026-12-20"})
    b = aufgaben.anlegen({"titel": "Vokabeln", "faellig": "2026-12-15T08:00"})
    c = aufgaben.anlegen({"titel": "Irgendwann"})
    assert [x["titel"] for x in aufgaben.alle()] == ["Vokabeln", "Referat", "Irgendwann"]
    aufgaben.aendern(b["id"], {"erledigt": True})
    alle = aufgaben.alle()
    assert alle[-1]["id"] == b["id"] and alle[-1]["erledigt_am"]
    aufgaben.aendern(b["id"], {"erledigt": False})
    assert next(x for x in aufgaben.alle() if x["id"] == b["id"])["erledigt_am"] is None
    for bad in ({"titel": ""}, {"titel": "x", "faellig": "morgen"}, {"titel": "x", "datei": "../etc/passwd"}):
        with pytest.raises(ValueError):
            aufgaben.anlegen(bad)
    aufgaben.loeschen(c["id"])
    assert len(aufgaben.alle()) == 2
    # Akari verschiebt eine verknüpfte Datei → Aufgabe zeigt auf den neuen Pfad
    aufgaben.aendern(a["id"], {"datei": "ITS/01_OSI/01_Altes_Blatt.pdf"})
    from akari.organize import after_moves
    after_moves([["ITS/01_OSI/01_Altes_Blatt.pdf", "ITS/02_Neu/01_Blatt.pdf"]])
    assert next(x for x in aufgaben.alle() if x["id"] == a["id"])["datei"] == "ITS/02_Neu/01_Blatt.pdf"


# ------------------------------------------------------------------ Präsentationen

SLIDES = {"titel": "Das OSI-Modell", "untertitel": "Referat ITS", "folien": [
    {"titel": "Überblick", "abschnitt": False, "punkte": ["7 Schichten", "Referenzmodell"], "notizen": "Hier erkläre ich das Modell."},
    {"titel": "Teil 2", "abschnitt": True, "punkte": [], "notizen": ""},
    {"titel": "Fazit", "abschnitt": False, "punkte": ["Wichtig für Fehlersuche"], "notizen": "Zusammenfassen."}]}

TALK = {"titel": "Das OSI-Modell", "dauer_minuten": 8, "einstieg": "Stellt euch vor …",
        "folien": [{"nr": i, "titel": f"Folie {i}", "stichpunkte": ["Punkt"], "sprechtext": "Ich sage etwas.", "sekunden": 60}
                   for i in range(1, 5)],
        "schluss": "Danke!", "rueckfragen": [{"frage": "Warum 7?", "antwort": "Historisch."}], "tipps": ["Langsam sprechen"]}


def test_praesentation_erstellen_und_vortrag(root, monkeypatch):
    from pptx import Presentation
    from akari import faecher, praesentation
    faecher.aendern("ITS", farbe="#2255aa")
    fake = _fake(monkeypatch, SLIDES, TALK)
    t = root / "ITS/01_OSI"
    pptx = praesentation.erstellen(t, log=print, thema="OSI für Einsteiger", folien=3, dauer=8, hinweise="locker")
    assert pptx.parent == t and pptx.name == "02_Präsentation_Das_OSI_Modell.pptx"
    prompt = fake.requests[0]["messages"][0]["content"]
    assert "„OSI für Einsteiger“" in prompt and "genau 3 Folien" in prompt and "locker" in prompt
    assert 'datei name="Altes Blatt' in prompt and fake.requests[0]["system"] == praesentation.SLIDE_SYSTEM
    prs = Presentation(str(pptx))
    assert len(prs.slides) == 4 and prs.slides[1].notes_slide.notes_text_frame.text == "Hier erkläre ich das Modell."
    st = L.State().get(L.rel(pptx))
    assert st["generiert"] and st["art"] == "material"

    texts = praesentation.slide_texts(pptx)
    assert texts[0]["text"].startswith("Das OSI-Modell") and texts[1]["notizen"] == "Hier erkläre ich das Modell."
    pdf = praesentation.vortrag(pptx, log=print)
    assert pdf.name == "03_Vortrag_Präsentation_Das_OSI_Modell.pdf"
    txt = pymupdf.open(pdf)[0].get_text()
    assert "Stellt euch vor" in txt and "Vorhandene Notizen: Hier erkläre ich" in fake.requests[1]["messages"][0]["content"]
    assert L.State().get(L.rel(pdf))["generiert"]

    # erzeugte Dateien fließen nicht wieder als Material in eine neue Präsentation ein
    fake = _fake(monkeypatch, SLIDES)
    praesentation.erstellen(t, log=print)
    assert "Präsentation" not in fake.requests[0]["messages"][0]["content"].split("<datei", 1)[1]
    with pytest.raises(Exception):
        praesentation.erstellen(root / "ITS", log=print)                 # nur in einem Thema
    with pytest.raises(Exception):
        praesentation.vortrag(root / "ITS/01_OSI", log=print)


# ------------------------------------------------------------------ Web

def test_planer_api(root, monkeypatch):
    from fastapi.testclient import TestClient
    from akari import users, web
    u = users.create("anna", "geheim123", admin=True, root=root)
    started = []
    monkeypatch.setattr(web.Worker, "start", lambda self: None)
    with TestClient(web.create_app(watch=False)) as c:
        c.cookies.set("akari_session", users.make_session(u))
        monkeypatch.setattr(web.Worker, "submit", lambda self, p, force=False, kind="ausfuellen", opts=None, **k:
                            started.append((p, kind, opts)) or SimpleNamespace(to_dict=lambda: {"ok": 1}))
        assert c.post("/api/faecher", json={"name": "LF9", "titel": "Netzwerke"}).status_code == 200
        assert c.post("/api/faecher", json={"name": "LF9"}).status_code == 400
        assert [f["name"] for f in c.get("/api/faecher").json()] == ["ITS", "LF9"]
        assert c.get("/api/tree").json()["faecher"][1]["titel"] == "Netzwerke"
        assert c.put("/api/faecher/LF9", json={"name": "LF10"}).json()["name"] == "LF10"
        assert c.put("/api/faecher/nix", json={"titel": "x"}).status_code == 404
        assert c.post("/api/faecher/LF10/einordnen", json={"entfernen": True}).status_code == 200
        assert c.delete("/api/faecher/ITS").status_code == 400
        assert c.delete("/api/faecher/LF10").json() == {"ok": True}
        assert c.post("/api/faecher/ITS/einordnen", json={"entfernen": True}).status_code == 400   # letztes Fach

        n = c.post("/api/noten", json={"fach": "ITS", "note": "2+", "art": "ex"}).json()
        assert n["wert"] == 1.7 and c.post("/api/noten", json={"fach": "ITS", "note": "9"}).status_code == 400
        assert c.put(f"/api/noten/{n['id']}", json={"note": "3"}).json()["wert"] == 3.0
        assert c.get("/api/noten").json()["gesamt"] == 3.0
        assert c.put("/api/notenarten", json={"arten": [{"id": "ex", "name": "Ex", "gewicht": 1}]}).status_code == 200
        assert c.delete(f"/api/noten/{n['id']}").json() == {"ok": True}

        a = c.post("/api/aufgaben", json={"titel": "Referat vorbereiten", "faellig": "2000-01-01", "fach": "ITS"}).json()
        c.post("/api/aufgaben", json={"titel": "Fertig", "erledigt": True})
        assert c.put(f"/api/aufgaben/{a['id']}", json={"notiz": "Folien"}).json()["titel"] == "Referat vorbereiten"
        with L.use_root(root):
            L.State().set_art("ITS/01_OSI/01_Altes_Blatt.pdf", "arbeitsblatt")
        s = c.get("/api/start").json()
        assert s["aufgaben_offen"] == 1 and s["ueberfaellig"] == 1 and s["aufgaben"][0]["notiz"] == "Folien"
        assert s["offene_blaetter"] == {"ITS": 1} and s["faecher"][0]["name"] == "ITS"

        assert c.post("/api/praesentation", json={"rel": "ITS/01_OSI", "folien": 5}).status_code == 200
        assert c.post("/api/praesentation", json={"rel": "ITS"}).status_code == 400
        assert c.post("/api/vortrag", json={"rel": "ITS/01_OSI/01_Altes_Blatt.pdf"}).status_code == 200
        assert c.post("/api/vortrag", json={"rel": "ITS/01_OSI"}).status_code == 400
        assert c.get("/seiten.js").status_code == 200
    kinds = [(k, o) for _, k, o in started]
    assert kinds[0] == ("einordnen", {"entfernen": True}) and kinds[1][0] == "praesentation" and kinds[1][1]["folien"] == 5
    assert kinds[2] == ("vortrag", None)
