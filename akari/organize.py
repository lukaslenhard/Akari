"""Einordnen: Claude schlägt Fach, Thema, Art und Titel vor – ablegen() setzt die (ggf. geänderte) Wahl um.
Außerdem: ein ganzes Fach einmalig neu ordnen (Plan → apply → undo)."""
from __future__ import annotations

import re
import shutil
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Callable

import pymupdf

from . import config as C
from . import library as L
from .claude_fill import ask_json
from .jsonio import read_json, write_json
from .naming import ARTEN, EINGANG, clean, display, is_topic, next_number, nfc, number_of, numbered, strip_number

_lock = threading.RLock()  # Nummernvergabe (ziel) und Verschieben gehören zusammen

ART_TEXT = """Arten:
- arbeitsblatt: enthält Aufgaben, Lücken, Tabellen oder Felder zum Bearbeiten (auch Lernsituationen und Skripte MIT Aufgaben)
- skript: reines Lern-/Infomaterial zum Lesen ohne Aufgaben (Infoblatt, Skript, Folien als PDF, Handout, Übersicht, Musterlösung, Teillösung, Anleitung) – auch wenn es als Word-Datei vorliegt
- material: alles andere (Software, Code, Bilder, Projekt-/Simulationsdateien, eigene Präsentationen, Gruppeneinteilungen, Organisatorisches)"""

VORSCHLAG_SCHEMA = {
    "type": "object",
    "properties": {
        "fach": {"type": "string"},
        "thema": {"type": "string"},
        "thema_ist_neu": {"type": "boolean"},
        "art": {"type": "string", "enum": list(ARTEN)},
        "titel": {"type": "string"},
        "begruendung": {"type": "string"},
    },
    "required": ["fach", "thema", "thema_ist_neu", "art", "titel", "begruendung"],
    "additionalProperties": False,
}

ORDNEN_SCHEMA = {
    "type": "object",
    "properties": {
        "themen": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "dateien": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"id": {"type": "integer"}, "art": {"type": "string", "enum": list(ARTEN)},
                                   "titel": {"type": "string"}},
                    "required": ["id", "art", "titel"], "additionalProperties": False}},
            },
            "required": ["name", "dateien"], "additionalProperties": False}},
    },
    "required": ["themen"],
    "additionalProperties": False,
}


def titel(s: str) -> str:
    """Titel säubern: kein 'ausgefüllt'/'Schüler'-Anhang, keine führende Nummer."""
    s = re.sub(r"(?i)[_\s-]*(ausgef(ü|ue)llt|schueler|schüler|sus)\b", "", strip_number(s)).strip(" _-")
    return s or "Ohne Titel"


# ---------------------------------------------------------------- Inhalte für Claude

def snippet(p: Path, chars: int = 1200) -> str:
    try:
        if p.is_dir():
            names = [f.relative_to(p).as_posix() for f in sorted(p.rglob("*")) if f.is_file()][:25]
            return "Ordner mit: " + ", ".join(names)
        suf = p.suffix.lower()
        if suf == ".pdf":
            with pymupdf.open(p) as d:
                txt = " ".join(d[i].get_text() for i in range(min(2, len(d))))
                return f"[{len(d)} Seite(n)] " + " ".join(txt.split())[:chars]
        if suf in C.CONVERTIBLE:
            pdf = L.convert_to_pdf(p)
            try:
                return snippet(pdf, chars)
            finally:
                shutil.rmtree(pdf.parent, ignore_errors=True)
        if suf in {".txt", ".md", ".csv", ".yml", ".yaml", ".py", ".sh", ".html"}:
            return " ".join(p.read_text(encoding="utf-8", errors="replace").split())[:chars]
    except Exception as e:  # Inhalt ist nur ein Hinweis – Fehler nicht durchreichen
        return f"(Inhalt nicht lesbar: {e})"
    return ""


def fach_overview(fach: Path) -> str:
    state = L.State()
    lines = []
    for t in L.topics(fach):
        e = L.topic_entry(t, fach, state, set())
        names = "; ".join(f"{x['name']} ({ARTEN[x['art']]})" for x in e["dateien"][:14])
        lj = f" [{e['lehrjahr']}. Lehrjahr]" if e.get("lehrjahr") else ""
        lines.append(f"- {t.name}{lj}: {names or '(leer)'}")
    return "\n".join(lines) or "(noch keine Themen)"


# ---------------------------------------------------------------- Vorschlag & Ablegen

def match_fach(name: str) -> Path | None:
    want = {nfc(name).strip().casefold(), clean(name, 40).casefold()}
    for f in L.faecher():
        if nfc(f.name).casefold() in want or clean(f.name, 40).casefold() in want:
            return f
    return None


def match_topic(fach: Path, name: str) -> Path | None:
    if not fach.is_dir() or not name.strip():
        return None
    want = {nfc(name).casefold(), clean(strip_number(name)).casefold()}
    for t in L.topics(fach):
        if nfc(t.name).casefold() in want or clean(strip_number(t.name)).casefold() in want:
            return t
    return None


def feste_faecher(ohne: set[str] = frozenset()) -> list[str]:
    """Die eingestellte Fächerliste (leer = noch keine Fächer → Claude darf ein neues vorschlagen)."""
    from . import faecher
    return [n for n in faecher.namen() if n not in ohne]


def faecher_kontext(ohne: set[str] = frozenset(), *, gruppe: bool = False) -> tuple[str, list[str]]:
    """Text für Claude mit allen wählbaren Fächern (voller Name und Themen) und die Namensliste fürs Schema."""
    from . import faecher
    fest = feste_faecher(ohne)
    zeilen = [f"- {faecher.label(n)}: " + (", ".join(t.name for t in L.topics(L.root() / n)) or "(noch keine Themen)")
              for n in fest]
    if fest:
        return ("Wähle das Fach aus dieser festen Liste – den Kurznamen vor dem „–“ exakt übernehmen. Es gibt KEINE "
                "weiteren Fächer; nimm das inhaltlich nächstliegende:\n" + "\n".join(zeilen)), fest
    return (("Vorhandene Fächer (Namen exakt übernehmen, wenn eins passt). " if gruppe else
             "Wähle das Fach aus dieser Liste (Namen exakt übernehmen). ") +
            "Ein neues Fach nur, wenn wirklich keins passt (dann kurzer üblicher Fachname bzw. Kürzel):\n(noch keine Fächer)"), []


def _mit_enum(schema: dict, namen: list[str], gruppe: bool = False) -> dict:
    """Schema-Kopie, in der „fach“ nur Werte aus der festen Liste annehmen darf."""
    if not namen:
        return schema
    import copy
    s = copy.deepcopy(schema)
    props = s["properties"]["dateien"]["items"]["properties"] if gruppe else s["properties"]
    props["fach"] = {"type": "string", "enum": namen}
    return s


def vorschlagen(p: Path, log: Callable[[str], None] = print, fach_fest: str | None = None,
                thema_fest: str | None = None, name: str | None = None, client=None,
                fach_frei: bool = False, ohne: set[str] = frozenset()) -> dict:
    """Claude schlägt Fach, Thema, Art und Titel vor (ohne etwas zu verschieben).
    fach_frei: auch bei einer Datei, die schon in einem Fach liegt, das Fach neu wählen; ohne: diese Fächer nicht."""
    fach = match_fach(fach_fest) if fach_fest else (None if fach_frei else L.location(p).fach)
    namen: list[str] = []
    if fach:
        kontext = f"Das Fach steht fest: „{fach.name}“ – gib es unverändert zurück.\nVorhandene Themen:\n{fach_overview(fach)}"
        loc = L.location(p)
        if loc.topic and not loc.originale and loc.fach == fach:
            kontext += f"\nDie Datei liegt bereits im Thema „{loc.topic}“ – behalte es, wenn es inhaltlich passt."
    else:
        kontext, namen = faecher_kontext(ohne)
        if fach_frei and L.location(p).fach and L.location(p).fach.name in namen:
            kontext += (f"\nDie Datei liegt bisher im Fach „{L.location(p).fach.name}“, Thema „{L.location(p).topic or '-'}“. "
                        "Behalte Fach und Thema, wenn sie passen; sonst wähle das passendere Fach.")
    if thema_fest:
        kontext += f"\nDas Thema ist vorgegeben: „{thema_fest}“ (thema_ist_neu=false)."
    prompt = f"""Ordne eine neue Datei in die Schulablage ein.
Schema: <Fach>/NN_Thema/NN_Titel – ein Thema ist eine Unterrichtseinheit; alle Dateien eines Themas liegen zusammen.

{ART_TEXT}

{kontext}

Thema: Gehört die Datei inhaltlich zu einem vorhandenen Thema, nimm es (thema = exakter Ordnername, thema_ist_neu = false). Sonst ein neues Thema: kurzer Name ohne Nummer (z. B. „IPv4 Subnetting“), thema_ist_neu = true. Lieber ein passendes vorhandenes Thema als viele Mini-Themen.
Titel: 2–6 Wörter zum Inhalt (z. B. „Subnetting Zusatzaufgaben“), ohne Nummer, Dateiendung, Lehrerkürzel, Version, Datum und ohne „ausgefüllt“. Kennungen wie „LS03“ oder „Teil 2“ behalten, wenn sie helfen.
Begründung: ein kurzer Satz auf Deutsch.

Datei: „{name or p.name}“ ({'Ordner' if p.is_dir() else p.suffix.lower() or 'ohne Endung'})
Inhalt (Anfang): {snippet(p) or '(kein Text)'}"""
    log("Claude schlägt Fach, Thema und Art vor …")
    d = ask_json(prompt, _mit_enum(VORSCHLAG_SCHEMA, namen), log=log, client=client)
    return _vorschlag(d, fach, thema_fest)


def _vorschlag(d: dict, fach=None, thema_fest: str | None = None) -> dict:
    """Claudes Antwort mit vorhandenen Fächern/Themen abgleichen."""
    f = fach or match_fach(d["fach"])
    t = match_topic(f, thema_fest or d["thema"]) if f else None
    return {"fach": f.name if f else clean(d["fach"], 40), "fach_neu": f is None,
            "thema": t.name if t else display(d["thema"]), "thema_neu": t is None,
            "art": d["art"], "titel": titel(d["titel"]), "begruendung": d["begruendung"]}


GRUPPE_SCHEMA = {
    "type": "object",
    "properties": {"dateien": {"type": "array", "items": {
        "type": "object",
        "properties": {"nr": {"type": "integer"}} | VORSCHLAG_SCHEMA["properties"],
        "required": ["nr"] + VORSCHLAG_SCHEMA["required"],
        "additionalProperties": False}}},
    "required": ["dateien"],
    "additionalProperties": False,
}


def vorschlagen_gruppe(dateien: list[tuple[Path, str]], ordner: str, bisher: list[str] | None = None,
                       fach_fest: str | None = None, log: Callable[[str], None] = print, client=None,
                       ohne: set[str] = frozenset(), hinweis: str = "") -> list[dict]:
    """Ein Ordner aus einem ZIP auf einmal: Claude schlägt für jede Datei Fach, Thema, Art und Titel vor.
    `dateien` = [(Pfad, Anzeigename)], `ordner` = Ordnerpfad im ZIP, `bisher` = Entscheidungen zu früheren Ordnern."""
    fach = match_fach(fach_fest) if fach_fest else None
    namen: list[str] = []
    if fach:
        kontext = f"Das Fach steht fest: „{fach.name}“ – gib es unverändert zurück.\nVorhandene Themen:\n{fach_overview(fach)}"
    else:
        kontext, namen = faecher_kontext(ohne, gruppe=True)
    if hinweis:
        kontext += "\n" + hinweis
    if bisher:
        kontext += ("\nSo wurden andere Ordner aus demselben Upload eingeordnet – bleib dabei konsistent "
                    "(gleiches Fach → exakt gleicher Fachname):\n" + "\n".join(f"- {b}" for b in bisher[-40:]))
    liste = "\n\n".join(f"[{i}] „{name}“ ({p.suffix.lower() or 'ohne Endung'})\nInhalt (Anfang): {snippet(p, 500) or '(kein Text)'}"
                         for i, (p, name) in enumerate(dateien, 1))
    prompt = f"""Ordne mehrere Dateien aus einem hochgeladenen ZIP in die Schulablage ein.
Schema: <Fach>/NN_Thema/NN_Titel – ein Thema ist eine Unterrichtseinheit; alle Dateien eines Themas liegen zusammen.

{ART_TEXT}

{kontext}

Die Dateien lagen im ZIP im Ordner „{ordner or '(oberste Ebene)'}“. Der Ordnerpfad ist ein starker Hinweis: Der oberste Ordner \
entspricht meist dem Fach, der Unterordner dem Thema. Übernimm deren Bedeutung, aber räume die Namen auf (ohne Nummern, \
Unterstriche, Lehrerkürzel, Schuljahr). Dateien aus demselben Ordner gehören normalerweise zum selben Thema. \
Steht vor einem Dateinamen ein Unterordner (z. B. „DQL/SQL5_Group By/Aufgaben.pdf“), ist er ein Hinweis auf das Thema \
oder den Titel; ein Ordner „old“ o. Ä. enthält ältere Fassungen.
Thema: Passt ein vorhandenes Thema, nimm es exakt (thema_ist_neu = false); sonst kurzer neuer Name ohne Nummer (thema_ist_neu = true).
Titel: 2–6 Wörter zum Inhalt, ohne Nummer, Dateiendung, Lehrerkürzel, Version und Datum. Kennungen wie „LS03“ oder „Teil 2“ behalten.
Begründung: ein kurzer Satz auf Deutsch.
Gib für JEDE Datei genau einen Eintrag mit ihrer Nummer zurück.

Dateien:
{liste}"""
    log(f"Claude ordnet {len(dateien)} Datei(en) aus „{ordner or 'ZIP'}“ ein …")
    d = ask_json(prompt, _mit_enum(GRUPPE_SCHEMA, namen, gruppe=True), log=log, client=client)
    by_nr = {e["nr"]: e for e in d["dateien"]}
    out = []
    for i, (p, name) in enumerate(dateien, 1):
        e = by_nr.get(i)
        out.append(_vorschlag(e, fach) if e else None)
    return out


def _fach_dir(name: str) -> Path:
    f = match_fach(name)
    if f:
        return f
    n = clean(name, 40)
    if n in L.ausgenommen() or n in (EINGANG, C.ORIGINALE) or n.startswith("."):
        raise ValueError(f"„{name}“ kann kein Fach sein")
    return L.root() / n


def ziel(p: Path, wahl: dict) -> dict:
    """Wohin würde p mit dieser Wahl wandern? (ohne zu verschieben) → {'pfad', 'thema_ordner', 'neu_fach', 'neu_thema'}"""
    fach = _fach_dir(wahl["fach"])
    topic = match_topic(fach, wahl["thema"])
    new_topic = topic is None
    if new_topic:
        topic = fach / numbered(next_number(fach, fach / C.ORIGINALE), wahl["thema"])
    loc = L.location(p) if L.root() in p.resolve().parents else L.Loc()
    same = (not new_topic) and loc.fach == fach and loc.topic == topic.name and not loc.rest
    n = number_of(p.name) if same and number_of(p.name) else next_number(topic, fach / C.ORIGINALE / topic.name)
    stem = numbered(n, titel(wahl["titel"]))
    if p.is_file() and L.is_filled(p):
        dest = topic / f"{stem}{C.FILLED_MARK}.pdf"
    elif loc.originale:
        dest = fach / C.ORIGINALE / topic.name / f"{stem}{p.suffix.lower()}"
    else:
        dest = topic / (stem if p.is_dir() else f"{stem}{p.suffix.lower()}")
    return {"pfad": dest, "thema_ordner": topic, "neu_fach": not fach.exists(), "neu_thema": new_topic}


def ablegen(p: Path, wahl: dict, log: Callable[[str], None] = print) -> Path:
    """Datei (oder Ordner) nach der Wahl {fach, thema, art, titel} umbenennen und verschieben – mit Originalen."""
    if wahl.get("art") not in ARTEN:
        raise ValueError("Art fehlt oder ist unbekannt")
    with _lock:
        return _ablegen(p, wahl, log)


def _ablegen(p: Path, wahl: dict, log: Callable[[str], None]) -> Path:
    z = ziel(p, wahl)
    dest = z["pfad"]
    fach = z["thema_ordner"].parent
    (fach / C.ORIGINALE).mkdir(parents=True, exist_ok=True)
    origs = L.originals_for(p) if p.is_file() and L.is_filled(p) else []
    pairs = []
    if p.resolve() != dest.resolve():
        old = L.rel(p) if L.root() in p.resolve().parents else None
        new = L.move(p, dest)
        if old:
            pairs.append([old, L.rel(new)])
        L.remove_empty_dirs(p.parent) if L.root() in p.resolve().parents else None
    else:
        new = p
    for o in origs:
        od = fach / C.ORIGINALE / z["thema_ordner"].name / (L.base_stem(new) + o.suffix.lower())
        if o.resolve() != od.resolve():
            old = L.rel(o)
            on = L.move(o, od)
            pairs.append([old, L.rel(on)])
            L.remove_empty_dirs(o.parent)
    after_moves(pairs)
    state = L.State()
    state.set_art(L.rel(new), wahl["art"])
    if z["neu_thema"] and wahl.get("lehrjahr"):
        state.set_thema(L.rel(z["thema_ordner"]), lehrjahr=int(wahl["lehrjahr"]))
    log(f"Abgelegt: {L.rel(new)}  ({ARTEN[wahl['art']]})")
    return new


def einordnen(p: Path, log: Callable[[str], None] = print, thema_fest: str | None = None,
              fach_hint: Path | None = None, client=None) -> tuple[Path, str]:
    """Automatisch: Vorschlag holen und direkt ablegen. → (neuer Pfad, art)"""
    v = vorschlagen(p, log, fach_fest=fach_hint.name if fach_hint else None, thema_fest=thema_fest, client=client)
    log(f"Vorschlag: {v['fach']} / {v['thema']} / {ARTEN[v['art']]} – {v['begruendung'][:160]}")
    return ablegen(p, v, log), v["art"]


def neu_einordnen(fach: Path, entfernen: bool = False, log: Callable[[str], None] = print, client=None) -> dict:
    """Alle Dateien eines Fachs von Claude prüfen lassen; was in ein anderes Fach der Liste gehört, wandert dorthin
    (mit Originalen). entfernen=True: das Fach wird aufgelöst – alles wandert in andere Fächer, danach ist es weg."""
    from . import faecher
    if fach.name not in faecher.namen():
        raise ValueError(f"„{fach.name}“ ist kein Fach")
    ohne = {fach.name} if entfernen else set()
    if entfernen and not feste_faecher(ohne):
        raise ValueError("Es gibt kein anderes Fach, in das die Dateien wandern könnten")
    state = L.State()
    gruppen = [(t, L.topic_entry(t, fach, state, set())) for t in L.topics(fach)]
    lose = L.topic_entry(None, fach, state, set())
    if lose["dateien"]:
        gruppen.append((None, lose))
    bisher: list[str] = []
    geprueft = verschoben = 0
    for t, entry in gruppen:
        items = []
        for d in entry["dateien"]:
            p = L.root() / (d["filled"] or d["rel"])
            if not p.exists():
                continue
            if d.get("zusammenfassung"):
                if entfernen:  # gehört zum aufgelösten Fach – in den Papierkorb statt in ein fremdes Fach
                    from . import trash
                    trash.delete(p)
                    log(f"Zusammenfassung in den Papierkorb: {d['name']}")
                continue
            items.append((p, d["name"] + (p.suffix.lower() if p.is_file() else "")))
        tname = t.name if t else "(nicht einsortiert)"
        hinweis = (f"Das Fach „{fach.name}“ wird aufgelöst: verteile die Dateien auf die Fächer der Liste." if entfernen else
                   f"Die Dateien liegen bisher im Fach „{fach.name}“, Thema „{tname}“. Behalte Fach und Thema, wenn sie "
                   "inhaltlich passen – nur was eindeutig in ein anderes Fach gehört, bekommt ein anderes.")
        for i in range(0, len(items), 15):
            chunk = items[i:i + 15]
            vs = vorschlagen_gruppe(chunk, f"{fach.name}/{tname}", bisher, log=log, client=client, ohne=ohne, hinweis=hinweis)
            for (p, name), v in zip(chunk, vs):
                geprueft += 1
                if v is None:
                    log(f"Kein Vorschlag für {name} – bleibt liegen")
                    continue
                bisher.append(f"{name} → {v['fach']} / {v['thema']}")
                if v["fach"] == fach.name and not entfernen:
                    continue
                if v.get("fach_neu"):
                    log(f"{name}: Claude wollte ein unbekanntes Fach „{v['fach']}“ – bleibt liegen")
                    continue
                if not p.exists():
                    continue
                ablegen(p, v, log)
                verschoben += 1
    log(f"{geprueft} Datei(en) geprüft, {verschoben} in andere Fächer verschoben")
    if entfernen:
        rest = faecher.dateien(fach.name)
        if rest:
            log(f"Im Fach liegen noch {rest} Datei(en) – es bleibt bestehen")
        else:
            faecher.entfernen(fach.name)
            log(f"Fach „{fach.name}“ entfernt")
    return {"geprueft": geprueft, "verschoben": verschoben}


def umkategorisieren(p: Path, art: str) -> Path:
    """Nur die Art ändern – die Datei bleibt, wo sie ist (Themenordner sind nicht nach Art getrennt)."""
    L.State().set_art(L.rel(p), art)
    return p


def after_moves(pairs: list[list[str]]):
    if pairs:
        from . import aufgaben
        aufgaben.datei_verschoben(pairs)
    state = L.State()
    specs = L.state_dir() / "specs"
    for a, b in pairs:
        state.rename(a, b)
        sp = specs / (a.replace("/", "__") + ".json")
        if sp.exists():
            sp.rename(specs / (b.replace("/", "__") + ".json"))


# ---------------------------------------------------------------- Neuordnen (Bestand eines Fachs)

def _walk(d: Path, top: bool = False):
    for e in sorted(d.iterdir(), key=lambda x: nfc(x.name).lower()):
        if e.name.startswith(".") or e.name == C.ORIGINALE:
            continue
        if e.is_file():
            yield e
        elif (top and is_topic(e.name)) or L._only_docs(e):
            yield from _walk(e)
        else:
            yield e


def collect(fach: Path) -> list[dict]:
    """Alle Einträge eines Fachs als Einheiten (ausgefüllt + Originale gehören zusammen)."""
    state = L.State()
    items, used = [], set()
    for f in _walk(fach, top=True):
        if f.is_file() and L.has_filled_sibling(f):
            continue
        kind = "ausgefuellt" if f.is_file() and L.is_filled(f) else ("ordner" if f.is_dir() else "datei")
        origs = L.originals_for(f) if kind == "ausgefuellt" else []
        used.update(origs)
        loc = L.location(f)
        lj = state.thema(L.rel(loc.fach / loc.topic)).get("lehrjahr") if loc.topic else None
        items.append({"main": f, "kind": kind, "originale": origs, "art": L.art_of(f, state), "lehrjahr": lj})
    odir = fach / C.ORIGINALE
    if odir.is_dir():
        groups: dict[tuple, list[Path]] = {}
        for o in sorted(odir.rglob("*")):
            if o.is_file() and o not in used and o.parent.name != "ZIP-Archive":
                groups.setdefault((o.parent, nfc(o.stem)), []).append(o)
        for grp in groups.values():
            grp.sort(key=lambda q: q.suffix.lower() != ".pdf")
            items.append({"main": grp[0], "kind": "original_ohne_ausgefuellt", "originale": grp[1:], "art": "arbeitsblatt",
                          "lehrjahr": None})
    for i, it in enumerate(items):
        it["id"] = i
    return items


def plan(fach: Path, log: Callable[[str], None] = print, client=None) -> dict:
    items = collect(fach)
    if not items:
        return {"fach": L.rel(fach), "moves": [], "themen": [], "arten": {}, "lehrjahre": {}}
    lines = []
    for it in items:
        art = {"ausgefuellt": "ausgefülltes Arbeitsblatt", "ordner": "Ordner", "datei": f"Datei ({ARTEN[it['art']]}?)",
               "original_ohne_ausgefuellt": "Original ohne ausgefüllte Version"}[it["kind"]]
        lj = f" | {it['lehrjahr']}. Lehrjahr" if it["lehrjahr"] else ""
        lines.append(f"{it['id']} | {it['main'].relative_to(fach).as_posix()} | {art}{lj} | {snippet(it['main'], 260)}")
    prompt = f"""Ordne ALLE Dateien des Fachs „{fach.name}“ neu in Themenordner.
Schema: NN_Thema/NN_Titel – Nummern vergibt das Programm in der Reihenfolge deiner Liste.

{ART_TEXT}
Ausgefüllte Arbeitsblätter sind immer „arbeitsblatt“.

Themen: Unterrichtseinheiten in zeitlicher Reihenfolge (frühere Lehrjahre zuerst, dann an vorhandenen Nummern und Lernsituationen orientiert). Zusammengehöriges (gleiches Dokument in mehreren Formaten, Begleitmaterial, Präsentation zur Gruppenarbeit) kommt ins gleiche Thema. Lieber wenige aussagekräftige Themen. Themenname kurz, ohne Nummer.
Titel: 2–6 Wörter zum Inhalt, ohne Nummer, Endung, Lehrerkürzel, Version, Datum und ohne „ausgefüllt“; Kennungen wie „LS03“, „6b“ oder „Teil 2“ behalten. Innerhalb eines Themas in sinnvoller Reihenfolge auflisten.
Jede id GENAU einmal verwenden.

Einträge (id | bisheriger Ort | Art | Textanfang):
""" + "\n".join(lines)
    log(f"Claude plant {fach.name} ({len(items)} Einträge) …")
    d = ask_json(prompt, ORDNEN_SCHEMA, log=log, effort="high", client=client)
    return build_plan(fach, items, d["themen"])


def build_plan(fach: Path, items: list[dict], themen: list[dict]) -> dict:
    """Themenliste [{name, dateien:[{id, art, titel}]}] → konkrete Verschiebungen."""
    by_id = {it["id"]: it for it in items}
    seen: set[int] = set()
    moves: list[tuple[Path, Path]] = []
    arten: dict[str, str] = {}
    lehrjahre: dict[str, int] = {}
    themen_out = []
    planned: set[Path] = set()

    def target(dst: Path) -> Path:
        base, i = dst, 2
        while dst in planned:
            dst = base.with_name(f"{base.stem} ({i}){base.suffix}"); i += 1
        planned.add(dst)
        return dst

    def relp(x: Path) -> str:
        return x.resolve().relative_to(L.root()).as_posix()

    themen = list(themen)
    missing = [i for i in by_id if i not in {x["id"] for t in themen for x in t["dateien"]}]
    if missing:
        themen.append({"name": "Sonstiges", "dateien": [{"id": i, "art": by_id[i]["art"],
                                                          "titel": strip_number(by_id[i]["main"].stem)} for i in missing]})
    tn = 0
    for t in themen:
        entries = [x for x in t["dateien"] if x["id"] in by_id and x["id"] not in seen]
        if not entries:
            continue
        tn += 1
        tname = numbered(tn, t["name"])
        tdir, odir = fach / tname, fach / C.ORIGINALE / tname
        listing, ljs = [], Counter()
        for k, x in enumerate(entries, 1):
            seen.add(x["id"])
            it = by_id[x["id"]]
            art = "arbeitsblatt" if it["kind"] in ("ausgefuellt", "original_ohne_ausgefuellt") else x["art"]
            if it["lehrjahr"]:
                ljs[it["lehrjahr"]] += 1
            stem = numbered(k, titel(x["titel"]))
            main = it["main"]
            if it["kind"] == "ausgefuellt":
                dst = target(tdir / f"{stem}{C.FILLED_MARK}.pdf")
                moves.append((main, dst)); arten[relp(dst)] = art
                for o in it["originale"]:
                    moves.append((o, target(odir / f"{stem}{o.suffix.lower()}")))
            elif it["kind"] == "original_ohne_ausgefuellt":
                for o in [main] + it["originale"]:
                    moves.append((o, target(odir / f"{stem}{o.suffix.lower()}")))
            else:
                for o in [main] + it["originale"]:
                    dst = target(tdir / (stem if o.is_dir() else f"{stem}{o.suffix.lower()}"))
                    moves.append((o, dst)); arten[relp(dst)] = art
            src = main.relative_to(fach).as_posix() if fach in main.parents else L.rel(main)
            listing.append(f"{stem}  [{ARTEN[art]}]   ← {src}")
        if ljs:
            lehrjahre[relp(tdir)] = ljs.most_common(1)[0][0]
        themen_out.append({"thema": tname, "dateien": listing})
    moves = [(a, b) for a, b in moves if a.resolve() != b.resolve()]
    return {"fach": L.rel(fach), "themen": themen_out, "arten": arten, "lehrjahre": lehrjahre,
            "moves": [[L.rel(a), relp(b)] for a, b in moves]}


def _journal_dir() -> Path:
    return L.state_dir() / "journal"


def _journal(j: Path, pl: dict, moves: list[list[str]], stage: Path | None):
    write_json(j, {"fach": pl["fach"], "weitere": pl.get("weitere", []), "moves": moves,
                   "stage": L.rel(stage) if stage else None}, private=False)


def _stage_in(moves: list[tuple[Path, Path]], stage: Path) -> list[tuple[Path, Path, Path]]:
    """Alles erst in den Zwischenordner (so stören sich Ketten und Tausch nicht) → [(quelle, zwischen, ziel)]."""
    staged = []
    for i, (src, dst) in enumerate(moves):
        tmp = stage / f"{i:04d}_{src.name}"
        shutil.move(str(src), tmp)
        staged.append((src, tmp, dst))
    return staged


def _rollback(staged: list[tuple[Path, Path, Path]], placed: dict[Path, Path]):
    """Nach einem Fehler: alles an den Ausgangsort zurück – erst in den Zwischenordner, damit Ketten nicht kollidieren."""
    for tmp, dst in placed.items():
        if dst.exists():
            shutil.move(str(dst), tmp)
    for src, tmp, _ in reversed(staged):
        if tmp.exists():
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp), L.unique(src))


def _move_staged(moves: list[tuple[Path, Path]], stage: Path) -> list[tuple[Path, Path]]:
    """Verschieben über den Zwischenordner, nie überschreiben; bei Fehlern alles zurück. → [(quelle, tatsächliches ziel)]"""
    stage.mkdir(parents=True)
    staged: list[tuple[Path, Path, Path]] = []
    placed: dict[Path, Path] = {}
    try:
        staged = _stage_in(moves, stage) if moves else []
        for _, tmp, dst in staged:
            dst = L.unique(dst)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp), dst)
            placed[tmp] = dst
    except BaseException:
        _rollback(staged or [(s, stage / f"{i:04d}_{s.name}", d) for i, (s, d) in enumerate(moves)], placed)
        if not any(stage.iterdir()):
            stage.rmdir()
        raise
    stage.rmdir()
    return [(src, placed[tmp]) for src, tmp, _ in staged]


def apply(pl: dict, log: Callable[[str], None] = print, name: str | None = None) -> Path | None:
    """Plan ausführen: erst alles in einen Zwischenordner, dann an die Zielorte. Journal (für Undo) vorher schreiben."""
    if not pl["moves"]:
        return None
    stamp = time.strftime('%Y%m%d-%H%M%S')
    stage = L.unique(L.state_dir() / f"ordnen-{stamp}")
    j = L.unique(_journal_dir() / f"{name or 'ordnen'}-{stamp}-{clean(pl['fach'], 40)}.json")
    _journal(j, pl, pl["moves"], stage)  # bricht der Prozess ab, findet undo die Dateien über das Journal
    try:
        moved = _move_staged([(L.safe_path(a), L.safe_path(b)) for a, b in pl["moves"]], stage)
    except BaseException:
        j.unlink(missing_ok=True)  # alles zurückgerollt – nichts rückgängig zu machen
        raise
    done = [[a, L.rel(dst)] for (a, _), (_, dst) in zip(pl["moves"], moved)]
    _journal(j, pl, done, None)
    after_moves(done)
    state = L.State()
    for r, art in pl.get("arten", {}).items():
        if (L.root() / r).exists():
            state.set_art(r, art)
    for r, lj in pl.get("lehrjahre", {}).items():
        state.set_thema(r, lehrjahr=lj)
    for fr in {pl["fach"], *pl.get("weitere", [])}:
        _cleanup(L.root() / fr)
    log(f"{len(done)} Verschiebungen – Journal: {L.rel(j)}")
    return j


def _cleanup(d: Path):
    L.prune_dirs(d, keep=frozenset({C.ORIGINALE}))
    if d.is_dir() and d.parent == L.root() and d.name.endswith("Lehrjahr"):
        L.prune_dirs(d, include_self=True)


def undo(journal: Path, log: Callable[[str], None] = print):
    data = read_json(journal)
    stage = L.safe_path(data["stage"]) if data.get("stage") else None
    moves = []
    for i, (a, b) in enumerate(data["moves"]):
        src = L.safe_path(b)
        if not src.exists() and stage:  # Abbruch mitten in apply: Datei liegt noch im Zwischenordner
            src = stage / f"{i:04d}_{Path(a).name}"
        if not src.exists():
            log(f"fehlt, übersprungen: {b}")
            continue
        moves.append((src, L.safe_path(a), b, a))
    moved = _move_staged([(src, dst) for src, dst, _, _ in moves], L.unique(L.state_dir() / f"rueckgaengig-{time.strftime('%Y%m%d-%H%M%S')}"))
    back = [[b, L.rel(dst)] for (_, _, b, _), (_, dst) in zip(moves, moved)]
    for (_, _, _, a), (_, dst) in zip(moves, moved):
        if L.rel(dst) != a:
            log(f"{a} gibt es schon – zurückgelegt als {L.rel(dst)}")
    after_moves(back)
    for fr in {data["fach"], *data.get("weitere", [])}:
        _cleanup(L.root() / fr)
    if stage and stage.is_dir():
        L.prune_dirs(stage, include_self=True)
    journal.rename(journal.with_suffix(".rueckgaengig.json"))
    log(f"{len(back)} Verschiebungen rückgängig gemacht.")


def describe(pl: dict) -> str:
    out = [f"== {pl['fach']}"]
    for t in pl["themen"]:
        lj = pl.get("lehrjahre", {}).get(f"{pl['fach']}/{t['thema']}")
        out.append(f"  {t['thema']}" + (f"   ({lj}. Lehrjahr)" if lj else ""))
        out += [f"      {x}" for x in t["dateien"]]
    return "\n".join(out)
