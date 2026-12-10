"""Ausfüllen über die Claude API.

Ablauf (vom Code gesteuert, kein Agent):
  1. Plan: Seitenbilder mit Koordinatenraster + exakte Layoutliste → Claude liefert Einträge (Structured Output).
  2. Rendern: Einträge blau ins PDF schreiben.
  3. Prüfen: gerenderte Seiten zurück an Claude; bei Problemen kommt eine korrigierte Liste (max. VERIFY_ROUNDS).
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Callable

import anthropic
import pymupdf

from . import config as C
from .pdflayout import page_layout, page_png
from .render import Appendix, Item, render

MAX_PAGES = 90

_ITEM = {
    "type": "object",
    "properties": {
        "page": {"type": "integer", "description": "Seitennummer, 1-basiert"},
        "kind": {"type": "string", "enum": ["text", "lines", "cross", "circle", "line"]},
        "x0": {"type": "number"}, "y0": {"type": "number"},
        "x1": {"type": "number"}, "y1": {"type": "number"},
        "text": {"type": "string"},
        "font_size": {"type": "number"},
        "align": {"type": "string", "enum": ["left", "center"]},
        "line_spacing": {"type": "number"},
    },
    "required": ["page", "kind", "x0", "y0", "x1", "y1", "text", "font_size", "align", "line_spacing"],
    "additionalProperties": False,
}
_APPENDIX = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "text": {"type": "string"}},
    "required": ["title", "text"],
    "additionalProperties": False,
}
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "is_worksheet": {"type": "boolean"},
        "reason": {"type": "string"},
        "items": {"type": "array", "items": _ITEM},
        "appendix": {"type": "array", "items": _APPENDIX},
        "notes": {"type": "string"},
    },
    "required": ["is_worksheet", "reason", "items", "appendix", "notes"],
    "additionalProperties": False,
}
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "all_ok": {"type": "boolean"},
        "problems": {"type": "array", "items": {"type": "string"}},
        "items": {"type": "array", "items": _ITEM},
        "appendix": {"type": "array", "items": _APPENDIX},
        "notes": {"type": "string"},
    },
    "required": ["all_ok", "problems", "items", "appendix", "notes"],
    "additionalProperties": False,
}

SYSTEM = """Du füllst Arbeitsblätter einer deutschen Berufsschule aus. Der Schüler macht eine Ausbildung zum Fachinformatiker für Systemintegration (Fächer u. a. IT-Systeme, IT-Technik, Anwendungsentwicklung/Programmierung, BGP – Betriebs- und Geschäftsprozesse, Deutsch, Englisch, Politik und Gesellschaft, Religion/Ethik). Deine Einträge werden später blau über das Original-PDF gelegt.

Du bekommst jede Seite zweimal: als Bild mit rotem Koordinatenraster (Linien alle 50 pt, beschriftet in PDF-Punkten) und als exakte Layoutliste (Textzeilen T mit Begrenzungsrahmen und Grundlinie, Unterstrich-Lücken U, waagerechte Linien H, senkrechte Linien V, Rechtecke/Zellen R, Ankreuzkästchen B). Koordinaten sind PDF-Punkte, Ursprung oben links, y wächst nach unten.

1. Arbeitsblatt oder nicht?
is_worksheet = true, wenn das Dokument Aufgaben oder Platz für Eintragungen durch den Schüler enthält (Lücken, Schreiblinien, leere Tabellenzellen, Ankreuzfragen, Fragen mit Antwortfeld, Skripte mit Aufgaben). false bei reinen Infotexten, Folien, Musterlösungen, Belegsätzen ohne Aufgaben, Einteilungslisten u. Ä. – dann items und appendix leer lassen und in reason kurz begründen.

2. Inhalt
- Beantworte jede Aufgabe fachlich richtig und präzise, so wie ein sehr guter Azubi: in der Sprache des Arbeitsblatts (Englisch-Blätter auf Englisch), knapp und stichpunktartig, wenn der Platz klein ist.
- Rechnungen: Ergebnis korrekt, mit kurzem Rechenweg, wenn Platz ist. Rechne sorgfältig nach (Subnetting, Kalkulation, Datenmengen, Einheiten).
- Vorhandene Antworten des Schülers (handschriftlich oder getippt) niemals überschreiben, wiederholen oder ihnen widersprechen – nur Lücken ergänzen. Vorgedruckte Beispiele sind keine Lücken.
- Name, Datum, Klasse und klassenspezifische Angaben (IP-Adressen des Schulnetzes, WLAN-Namen, Raumnummern) leer lassen.
- Messwerte, die man nur selbst ermitteln kann: typischen Richtwert mit „ca.“ eintragen und in notes darauf hinweisen.
- Meinungs- und Reflexionsfragen: eine plausible, begründete Antwort in der Ich-Form.
- Wird ein separates Blatt verlangt, eine größere Zeichnung, oder reicht der Platz klar nicht: vollständige Lösung als appendix-Eintrag (title z. B. „Lösung zu Aufgabe 3“) und im Feld kurz „→ siehe Lösungsblatt“.

3. Platzierung (wichtig – nichts darf gedruckten Text überdecken)
- Nutze die exakten Koordinaten aus der Layoutliste; das Raster dient nur der Orientierung.
- kind "lines": Text auf Schreiblinien (H-Linien oder U-Lücken). x0/x1 = Linienanfang/-ende, y0 = y der ersten benutzten Linie, y1 = y der letzten benutzten Linie, line_spacing = Abstand der Linien. Der Text wird direkt auf die Linie geschrieben. Für eine einzelne Lücke: y0 = y1 = Grundlinie, line_spacing = 0.
- kind "text": freier Platz oder Tabellenzelle; x0,y0,x1,y1 = Rechteck innerhalb der Zelle mit ca. 2 pt Abstand zum Rand. Text wird umbrochen und bei Bedarf verkleinert.
- kind "cross": Kreuz in ein Ankreuzkästchen; Rechteck = Kästchengrenzen (aus B: Mitte ± s/2).
- kind "circle": Wort/Option einkreisen; Rechteck etwas größer als das Wort.
- kind "line": Verbindungslinie für Zuordnungsaufgaben von (x0,y0) nach (x1,y1).
- font_size meist 8–10, in engen Zellen 6–7. align "center" nur für kurze Einträge in schmalen Zellen. Bei kind ≠ "lines" ist line_spacing 0; bei cross/circle/line ist text leer.

4. notes: 1–3 kurze deutsche Sätze für den Schüler: getroffene Annahmen, bewusst leer gelassene Felder, Richtwerte."""

REVIEW_PROMPT = """Hier sind die gerenderten Seiten mit deinen Einträgen in Blau (wieder mit Raster). {probs}
Prüfe jede Seite genau:
- Überdeckt ein blauer Eintrag gedruckten Text, ragt er aus seiner Zelle/Linie heraus oder steht er in der falschen Zeile/Spalte?
- Ist Text abgeschnitten, unlesbar klein oder zu groß?
- Fehlt eine Aufgabe oder Lücke? Ist eine Antwort fachlich falsch?
Wenn alles passt: all_ok = true, problems = [], items = [], appendix = [], notes = "".
Sonst: all_ok = false, problems kurz auflisten, und items + appendix VOLLSTÄNDIG neu angeben (die neue Liste ersetzt die alte komplett, auch unveränderte Einträge wieder aufnehmen); notes wie zuvor."""


class FillError(RuntimeError):
    pass


@dataclass
class FillResult:
    is_worksheet: bool
    reason: str
    items: list[Item] = field(default_factory=list)
    appendix: list[Appendix] = field(default_factory=list)
    notes: str = ""
    problems: list[str] = field(default_factory=list)
    rounds: int = 0
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0})

    def cost_usd(self) -> float | None:
        price = {"claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.1, 0.5),
                 "claude-fable-5-2": (8, 40)}.get(C.MODEL)
        if not price:
            return None
        u = self.usage
        return (u["input"] * price[0] + u["cache_write"] * price[0] * 1.25 + u["cache_read"] * price[0] * 0.1
                + u["output"] * price[1]) / 1e6


def _img(png: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.standard_b64encode(png).decode()}}


def _dpi(n: int) -> int:
    return 110 if n <= 12 else 85 if n <= 30 else 65


class Filler:
    def __init__(self, log: Callable[[str], None] = print, client: anthropic.Anthropic | None = None):
        self.log = log
        self.client = client or anthropic.Anthropic()

    def _call(self, messages: list, schema: dict, result: FillResult) -> tuple[dict, list]:
        try:
            with self.client.beta.messages.stream(
                model=C.MODEL,
                max_tokens=64000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=SYSTEM,
                thinking={"type": "adaptive"},
                output_config={"effort": C.EFFORT, "format": {"type": "json_schema", "schema": schema}},
                cache_control={"type": "ephemeral"},
                messages=messages,
            ) as stream:
                msg = stream.get_final_message()
        except anthropic.AuthenticationError as e:
            raise FillError("Claude-API: Anmeldung fehlgeschlagen – ANTHROPIC_API_KEY prüfen") from e
        except anthropic.PermissionDeniedError as e:
            raise FillError(f"Claude-API: keine Berechtigung ({e.message})") from e
        except anthropic.RateLimitError as e:
            raise FillError("Claude-API: Rate-Limit erreicht, später erneut versuchen") from e
        except anthropic.BadRequestError as e:
            raise FillError(f"Claude-API lehnt die Anfrage ab: {e.message}") from e
        except anthropic.APIStatusError as e:
            raise FillError(f"Claude-API-Fehler {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise FillError("Keine Verbindung zur Claude-API") from e
        except TypeError as e:
            if "authentication" in str(e):
                raise FillError("Keine Claude-API-Zugangsdaten: `ant auth login` ausführen oder ANTHROPIC_API_KEY setzen") from e
            raise

        u = msg.usage
        result.usage["input"] += u.input_tokens or 0
        result.usage["output"] += u.output_tokens or 0
        result.usage["cache_read"] += u.cache_read_input_tokens or 0
        result.usage["cache_write"] += u.cache_creation_input_tokens or 0
        if msg.stop_reason == "refusal":
            raise FillError("Claude hat das Ausfüllen abgelehnt"
                            + (f" ({msg.stop_details.explanation})" if msg.stop_details else ""))
        if msg.stop_reason == "max_tokens":
            raise FillError("Antwort von Claude war zu lang und wurde abgeschnitten")
        text = "".join(b.text for b in msg.content if b.type == "text")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise FillError("Claude hat kein gültiges JSON geliefert") from e
        return data, msg.content

    def fill(self, src: str, dst: str, context: str) -> FillResult:
        doc = pymupdf.open(src)
        n = len(doc)
        if n > MAX_PAGES:
            raise FillError(f"{n} Seiten – zu lang für einen Durchgang (max. {MAX_PAGES})")
        dpi = _dpi(n)
        self.log(f"Analysiere {n} Seite(n) …")
        content: list = []
        for i in range(n):
            content.append({"type": "text", "text": page_layout(doc[i])})
            content.append(_img(page_png(doc, i, dpi)))
        doc.close()
        content.append({"type": "text", "text": f"Datei: {context}\nFülle das Arbeitsblatt aus."})
        messages = [{"role": "user", "content": content}]

        result = FillResult(is_worksheet=False, reason="")
        self.log(f"Claude ({C.MODEL}, effort {C.EFFORT}) erstellt die Antworten …")
        data, raw = self._call(messages, PLAN_SCHEMA, result)
        result.is_worksheet, result.reason, result.notes = data["is_worksheet"], data["reason"], data["notes"]
        if not result.is_worksheet:
            self.log(f"Kein Arbeitsblatt: {result.reason}")
            return result
        result.items = [Item(**it) for it in data["items"]]
        result.appendix = [Appendix(**a) for a in data["appendix"]]
        self.log(f"{len(result.items)} Einträge, {len(result.appendix)} Lösungsblatt-Abschnitt(e) – rendere …")
        result.problems = render(src, dst, result.items, result.appendix)

        for rnd in range(1, C.VERIFY_ROUNDS + 1):
            messages.append({"role": "assistant", "content": raw})
            filled = pymupdf.open(dst)
            idxs = sorted({it.page - 1 for it in result.items if 1 <= it.page <= n} | set(range(n, len(filled))))
            review: list = []
            for idx in idxs[:40]:
                review.append({"type": "text", "text": f"Seite {idx + 1}" + (" (Lösungsblatt)" if idx >= n else "")})
                review.append(_img(page_png(filled, idx, dpi)))
            filled.close()
            probs = ("Der Renderer meldet: " + "; ".join(result.problems)) if result.problems else ""
            review.append({"type": "text", "text": REVIEW_PROMPT.format(probs=probs)})
            messages.append({"role": "user", "content": review})
            self.log(f"Prüfrunde {rnd}: Claude kontrolliert das Ergebnis …")
            data, raw = self._call(messages, REVIEW_SCHEMA, result)
            result.rounds = rnd
            if data["all_ok"]:
                self.log("Prüfung bestanden.")
                break
            self.log("Korrekturen: " + "; ".join(data["problems"])[:300])
            result.items = [Item(**it) for it in data["items"]]
            result.appendix = [Appendix(**a) for a in data["appendix"]]
            if data["notes"]:
                result.notes = data["notes"]
            result.problems = render(src, dst, result.items, result.appendix)
        return result
