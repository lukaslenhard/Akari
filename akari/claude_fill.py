"""Ausfüllen über die Claude API.

Ablauf (vom Code gesteuert, kein Agent):
  1. Plan: Seitenbilder mit Koordinatenraster + exakte Layoutliste → Claude liefert Einträge (Structured Output).
  2. Rendern: Einträge blau ins PDF schreiben.
  3. Prüfen: gerenderte Seiten mit Einträgen in neuem, schlankem Kontext zurück an Claude; bei Problemen kommen nur
     Korrekturen (zu entfernende Nummern + neue Einträge), max. VERIFY_ROUNDS Runden.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Callable

import anthropic
import httpx
import pymupdf

from pathlib import Path

from . import config as C
from . import settings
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
        "remove": {"type": "array", "items": {"type": "integer"}, "description": "Nummern der Einträge, die wegfallen oder ersetzt werden"},
        "items": {"type": "array", "items": _ITEM, "description": "nur neue bzw. ersetzende Einträge"},
        "appendix_changed": {"type": "boolean"},
        "appendix": {"type": "array", "items": _APPENDIX},
    },
    "required": ["all_ok", "problems", "remove", "items", "appendix_changed", "appendix"],
    "additionalProperties": False,
}

SYSTEM = """Du füllst Arbeitsblätter einer deutschen Berufsschule aus. Der Schüler macht eine Ausbildung zum Fachinformatiker für Systemintegration (Fächer u. a. IT-Systeme, IT-Technik, Anwendungsentwicklung/Programmierung, BGP – Betriebs- und Geschäftsprozesse, Deutsch, Englisch, Politik und Gesellschaft, Religion/Ethik). Deine Einträge werden später blau über das Original-PDF gelegt.

Du bekommst jede Seite zweimal: als Bild mit rotem Koordinatenraster (Linien alle 50 pt, beschriftet in PDF-Punkten) und als exakte Layoutliste (Textzeilen T mit Begrenzungsrahmen, Grundlinie b und Schriftgröße sz, Unterstrich-Lücken U, waagerechte Linien H, senkrechte Linien V, Rechtecke/Zellen R, Ankreuzkästchen B). Koordinaten sind PDF-Punkte, Ursprung oben links, y wächst nach unten.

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

REVIEW_PROMPT = """Prüfe ein bereits ausgefülltes Arbeitsblatt. Die Bilder zeigen die Seiten mit den Einträgen in Blau (mit rotem Koordinatenraster in PDF-Punkten). {probs}
Bisherige Einträge (Nr. Seite kind x0,y0,x1,y1 font_size line_spacing align: Text):
{items}

Prüfe jede Seite genau:
- Überdeckt ein blauer Eintrag gedruckten Text, ragt er aus seiner Zelle/Linie heraus oder steht er in der falschen Zeile/Spalte?
- Ist Text abgeschnitten, unlesbar klein oder zu groß?
- Fehlt eine Aufgabe oder Lücke? Ist eine Antwort eindeutig fachlich falsch? Richtige Antworten nicht umformulieren.
Wenn alles passt: all_ok = true, problems = [], remove = [], items = [], appendix_changed = false, appendix = [].
Sonst: all_ok = false, problems kurz auflisten, nur die Korrekturen angeben: remove = Nummern der Einträge, die wegfallen oder ersetzt werden; items = nur neue bzw. ersetzende Einträge (vollständig, mit vollem Text); alle anderen Einträge bleiben unverändert. appendix_changed = true nur, wenn das Lösungsblatt geändert werden muss – dann appendix vollständig neu, sonst appendix = []."""


PLAN_PROMPT = "Datei: {context}\nFülle das Arbeitsblatt aus."

ASK_SYSTEM = """Du hilfst, die Unterrichtsdateien eines Berufsschülers (Fachinformatiker Systemintegration) ordentlich abzulegen. Antworte ausschließlich mit dem verlangten JSON. Titel und Themennamen sind kurz, sachlich und auf Deutsch (bei Englisch-Material dürfen sie englisch sein), ohne Lehrerkürzel, Versionsnummern, Klassen- oder Datumscodes."""


class FillError(RuntimeError):
    pass


class RetryableFillError(FillError):
    """Vorübergehend: keine Verbindung, Server überlastet, Rate-Limit – später automatisch erneut versuchen."""


# Meldungen von Claude Code, die auf Netz-/Serverprobleme hindeuten
_NET_HINTS = ("connection error", "unable to connect", "network", "fetch failed", "econnrefused", "econnreset",
              "enotfound", "eai_again", "etimedout", "socket hang up", "timed out", "timeout", "overloaded",
              "api error: 5", "internal server error", "service unavailable", "bad gateway")


def _net_problem(msg: str) -> bool:
    m = msg.lower()
    return any(h in m for h in _NET_HINTS) and "usage limit" not in m


@dataclass
class FillResult:
    is_worksheet: bool
    reason: str
    items: list[Item] = field(default_factory=list)
    appendix: list[Appendix] = field(default_factory=list)
    notes: str = ""
    problems: list[str] = field(default_factory=list)
    rounds: int = 0
    unverified: str = ""  # Grund, falls eine Prüfrunde abgebrochen ist (Ergebnis trotzdem gespeichert)
    backend: str = "api"
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0})

    def add_usage(self, u):
        """Token-Verbrauch addieren – u ist das Usage-Objekt der API oder das usage-Dict von Claude Code."""
        for k, src in (("input", "input_tokens"), ("output", "output_tokens"),
                       ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
            self.usage[k] += (u.get(src) if isinstance(u, dict) else getattr(u, src, None)) or 0

    def set_answers(self, data: dict):
        self.items = [Item(**it) for it in data["items"]]
        self.appendix = [Appendix(**a) for a in data["appendix"]]

    def apply_review(self, data: dict) -> bool:
        """Korrekturen der Prüfrunde einarbeiten (remove = 1-basierte Nummern, items = neue/ersetzende Einträge).
        Gibt zurück, ob sich etwas geändert hat."""
        drop = {n for n in data["remove"] if 1 <= n <= len(self.items)}
        new = [Item(**it) for it in data["items"]]
        if len(drop) == len(self.items) and not new:  # alles löschen ohne Ersatz ist sicher ein Fehler
            drop = set()
        changed = bool(drop or new)
        if changed:
            self.items = [it for i, it in enumerate(self.items, 1) if i not in drop] + new
        if data["appendix_changed"]:
            self.appendix = [Appendix(**a) for a in data["appendix"]]
            changed = True
        return changed

    def item_list(self) -> str:
        """Kompakte, nummerierte Liste der Einträge für die Prüfrunde."""
        return "\n".join(f"{i}. S{it.page} {it.kind} {it.x0:.0f},{it.y0:.0f},{it.x1:.0f},{it.y1:.0f} {it.font_size:g} "
                         f"{it.line_spacing:g} {it.align}" + (f": {it.text}" if it.text else "")
                         for i, it in enumerate(self.items, 1))

    def cost_usd(self) -> float | None:
        if self.backend != "api":
            return None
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


def _content(pages: list[tuple[str, bytes]], prompt: str) -> list:
    """Eine Nachricht aus (Text, Bild)-Paaren pro Seite plus Auftrag – identisch für API und Abo."""
    content: list = []
    for text, png in pages:
        content += [{"type": "text", "text": text}, _img(png)]
    content.append({"type": "text", "text": prompt})
    return content


class ApiBackend:
    """Claude API (Anthropic SDK) – wird nach Verbrauch über die Claude Console abgerechnet."""
    name, label = "api", "Claude API"

    def __init__(self, client: anthropic.Anthropic | None = None):
        if client is None:
            from . import claude_login
            key = claude_login.api_key()
            client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
        self.client = client
        self.messages: list = []

    def _call(self, schema: dict, result: FillResult, effort: str | None = None, system: str = "") -> dict:
        try:
            with self.client.beta.messages.stream(
                model=C.MODEL,
                max_tokens=64000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system or SYSTEM,
                thinking={"type": "adaptive"},
                output_config={"effort": effort or C.EFFORT, "format": {"type": "json_schema", "schema": schema}},
                cache_control={"type": "ephemeral"},
                messages=self.messages,
            ) as stream:
                msg = stream.get_final_message()
        except anthropic.AuthenticationError as e:
            raise FillError("Claude-API: Anmeldung fehlgeschlagen – `ant auth login` erneut ausführen oder API-Key prüfen") from e
        except anthropic.PermissionDeniedError as e:
            raise FillError(f"Claude-API: keine Berechtigung ({e.message})") from e
        except anthropic.RateLimitError as e:
            raise RetryableFillError("Claude-API: Rate-Limit erreicht") from e
        except anthropic.BadRequestError as e:
            raise FillError(f"Claude-API lehnt die Anfrage ab: {e.message}") from e
        except anthropic.APIStatusError as e:
            cls = RetryableFillError if e.status_code >= 500 else FillError
            raise cls(f"Claude-API-Fehler {e.status_code}: {e.message}") from e
        except (anthropic.APIConnectionError, httpx.TransportError) as e:  # auch Abbruch mitten im Stream
            raise RetryableFillError("Keine Verbindung zur Claude-API") from e
        except anthropic.APIError as e:  # z. B. Fehler-Event mitten im Stream
            raise FillError(f"Claude-API-Fehler: {e.message}") from e
        except TypeError as e:
            if "authentication" in str(e):
                raise FillError("Keine Claude-API-Zugangsdaten: `ant auth login` ausführen oder ANTHROPIC_API_KEY setzen") from e
            raise

        result.add_usage(msg.usage)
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
        return data

    def plan(self, pages: list[tuple[str, bytes]], context: str, result: FillResult) -> dict:
        self.messages = [{"role": "user", "content": _content(pages, PLAN_PROMPT.format(context=context))}]
        return self._call(PLAN_SCHEMA, result)

    def review(self, pages: list[tuple[str, bytes]], prompt: str, result: FillResult) -> dict:
        self.messages = [{"role": "user", "content": _content(pages, prompt)}]  # neuer Kontext ohne Plan-Bilder
        return self._call(REVIEW_SCHEMA, result, effort=C.REVIEW_EFFORT)

    def ask(self, prompt: str, schema: dict, effort: str, result: FillResult, files: dict[str, str] | None = None,
            system: str = "") -> dict:
        for name, text in (files or {}).items():
            prompt += f'\n\n<datei name="{name}">\n{text}\n</datei>'
        self.messages = [{"role": "user", "content": prompt}]
        return self._call(schema, result, effort=effort, system=system or ASK_SYSTEM)

    def close(self):
        pass


class AboBackend:
    """Claude Code im Headless-Modus (`claude -p`) – nutzt das Claude-Abo, keine API-Kosten."""
    name, label = "abo", "Claude-Abo (Claude Code)"
    _STRIP = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_BASE_URL")

    def __init__(self):
        exe = C.CLAUDE_BIN or shutil.which("claude")
        if exe and not Path(exe).exists():
            exe = None
        if not exe:
            raise FillError("Claude Code (`claude`) ist nicht installiert")
        self.exe = exe
        self.dir = Path(tempfile.mkdtemp(prefix="akari-cc-"))  # leerer Arbeitsordner, Claude bekommt keine Werkzeuge

    def _run(self, content: str | list, schema: dict, result: FillResult, effort: str | None = None,
             system: str = "") -> dict:
        """Ein Aufruf = eine Nachricht. Bilder gehen per stream-json direkt mit (wie bei der API) statt über
        Read-Werkzeugaufrufe – jeder Werkzeug-Turn würde den ganzen Kontext erneut verbrauchen."""
        cmd = [self.exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--json-schema", json.dumps(schema), "--tools", "", "--permission-mode", "dontAsk", "--strict-mcp-config",
               "--model", C.ABO_MODEL, "--effort", effort or C.EFFORT, "--append-system-prompt", system or SYSTEM]
        msg = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
        # API-Zugangsdaten entfernen, damit Claude Code garantiert über das Abo läuft
        env = {k: v for k, v in os.environ.items() if k not in self._STRIP}
        from . import claude_login
        token = claude_login.oauth_token()  # über die Weboberfläche eingerichtetes Abo-Token
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
        try:
            p = subprocess.run(cmd, input=msg + "\n", cwd=self.dir, env=env, capture_output=True, text=True,
                               timeout=1800)
        except subprocess.TimeoutExpired as e:
            raise RetryableFillError("Claude Code hat nach 30 Minuten nicht geantwortet") from e

        def fail(msg: str):
            raise (RetryableFillError if _net_problem(msg) else FillError)("Claude Code: " + msg[:300])
        d = None
        for line in (p.stdout or "").splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "result":
                d = ev
        if d is None:
            fail((p.stderr or p.stdout or "").strip() or f"Exit-Code {p.returncode}")
        if d.get("is_error") or d.get("subtype") != "success" or d.get("structured_output") is None:
            fail(str(d.get("result") or d.get("subtype") or "unbekannter Fehler"))
        result.add_usage(d.get("usage") or {})
        return d["structured_output"]

    def plan(self, pages: list[tuple[str, bytes]], context: str, result: FillResult) -> dict:
        return self._run(_content(pages, PLAN_PROMPT.format(context=context)), PLAN_SCHEMA, result)

    def review(self, pages: list[tuple[str, bytes]], prompt: str, result: FillResult) -> dict:
        return self._run(_content(pages, prompt), REVIEW_SCHEMA, result, effort=C.REVIEW_EFFORT)

    def ask(self, prompt: str, schema: dict, effort: str, result: FillResult, files: dict[str, str] | None = None,
            system: str = "") -> dict:
        # Material geht wie bei der API im Text mit (per stdin, keine Grenze für Kommandozeilen-Argumente)
        for name, text in (files or {}).items():
            prompt += f'\n\n<datei name="{name}">\n{text}\n</datei>'
        return self._run(prompt, schema, result, effort=effort, system=system or ASK_SYSTEM)

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class Filler:
    """Gemeinsamer Ablauf (Plan → Rendern → Prüfen) für beide Backends."""

    def __init__(self, log: Callable[[str], None] = print, client: anthropic.Anthropic | None = None,
                 backend: str | None = None):
        self.log = log
        self.client = client
        self.order = ["api"] if client is not None else settings.backend_order(backend)

    def _make(self, name: str):
        return ApiBackend(self.client) if name == "api" else AboBackend()

    def fill(self, src: str, dst: str, context: str) -> FillResult:
        with pymupdf.open(src) as doc:
            n = len(doc)
            if n > MAX_PAGES:
                raise FillError(f"{n} Seiten – zu lang für einen Durchgang (max. {MAX_PAGES})")
            dpi = _dpi(n)
            self.log(f"Analysiere {n} Seite(n) …")
            pages = [(page_layout(doc[i]), page_png(doc, i, dpi)) for i in range(n)]
        net = None  # erster Verbindungsfehler – entscheidet, ob später automatisch neu versucht wird
        for k, name in enumerate(self.order):
            backend = None
            try:  # FillError kommt nur aus der Planung – Prüfrunden-Fehler fängt _fill_with selbst ab
                backend = self._make(name)
                return self._fill_with(backend, pages, n, dpi, src, dst, context)
            except FillError as e:
                if isinstance(e, RetryableFillError) and net is None:
                    net = e
                if k + 1 < len(self.order):
                    nxt = self._make_label(self.order[k + 1])
                    self.log(f"{backend.label if backend else name} fehlgeschlagen ({e}) – versuche {nxt} …")
                    continue
                if net is not None and not isinstance(e, RetryableFillError):
                    raise RetryableFillError(f"{net} (danach: {e})") from e
                raise
            finally:
                if backend:
                    backend.close()
        raise FillError("kein Backend verfügbar")

    @staticmethod
    def _make_label(name: str) -> str:
        return ApiBackend.label if name == "api" else AboBackend.label

    def _fill_with(self, backend, pages, n, dpi, src, dst, context) -> FillResult:
        result = FillResult(is_worksheet=False, reason="", backend=backend.name)
        model = C.MODEL if backend.name == "api" else C.ABO_MODEL
        self.log(f"{backend.label} ({model}, effort {C.EFFORT}) erstellt die Antworten …")
        data = backend.plan(pages, context, result)
        result.is_worksheet, result.reason, result.notes = data["is_worksheet"], data["reason"], data["notes"]
        if not result.is_worksheet:
            self.log(f"Kein Arbeitsblatt: {result.reason}")
            return result
        result.set_answers(data)
        self.log(f"{len(result.items)} Einträge, {len(result.appendix)} Lösungsblatt-Abschnitt(e) – rendere …")
        result.problems = render(src, dst, result.items, result.appendix)

        review_dpi = min(dpi, 85)  # zum Prüfen reicht eine niedrigere Auflösung
        for rnd in range(1, C.VERIFY_ROUNDS + 1):
            # nur Seiten mit Einträgen; das Lösungsblatt ist reiner Text von Claude und wird nicht als Bild geprüft
            with pymupdf.open(dst) as filled:
                idxs = sorted({it.page - 1 for it in result.items if 1 <= it.page <= n})
                review = [(f"Seite {i + 1}", page_png(filled, i, review_dpi)) for i in idxs[:40]]
            if not review:
                break
            probs = ("Der Renderer meldet: " + "; ".join(result.problems)) if result.problems else ""
            self.log(f"Prüfrunde {rnd}: Claude kontrolliert das Ergebnis …")
            try:
                data = backend.review(review, REVIEW_PROMPT.format(probs=probs, items=result.item_list()), result)
            except FillError as e:  # Antworten sind schon fertig gerendert – nicht wegwerfen
                result.unverified = str(e)
                self.log(f"Prüfrunde {rnd} abgebrochen ({e}) – Ergebnis wird ungeprüft gespeichert.")
                break
            result.rounds = rnd
            if data["all_ok"]:
                self.log("Prüfung bestanden.")
                break
            self.log("Korrekturen: " + "; ".join(data["problems"])[:300])
            if not result.apply_review(data):
                self.log("Korrektur ohne Änderungen – behalte die bisherigen Antworten")
                break
            result.problems = render(src, dst, result.items, result.appendix)
        return result


def ask_json(prompt: str, schema: dict, log: Callable[[str], None] = print, effort: str = "medium",
             backend: str | None = None, client: anthropic.Anthropic | None = None,
             files: dict[str, str] | None = None, system: str = "", usage: dict | None = None) -> dict:
    """Text-Frage mit JSON-Antwort über das eingestellte Backend (mit Rückfall wie beim Ausfüllen).

    files: zusätzliche Texte (Name → Inhalt); usage: wird mit backend/Token/Kosten befüllt."""
    order = ["api"] if client is not None else settings.backend_order(backend)
    net = None
    for k, name in enumerate(order):
        b = None
        try:
            b = ApiBackend(client) if name == "api" else AboBackend()
            res = FillResult(is_worksheet=False, reason="", backend=name)
            out = b.ask(prompt, schema, effort, res, files=files, system=system)
            if usage is not None:
                usage.update(backend=name, tokens=res.usage, kosten=res.cost_usd())
            return out
        except FillError as e:
            if isinstance(e, RetryableFillError) and net is None:
                net = e
            if k + 1 < len(order):
                log(f"{name} fehlgeschlagen ({e}) – versuche {order[k + 1]} …")
                continue
            if net is not None and not isinstance(e, RetryableFillError):
                raise RetryableFillError(f"{net} (danach: {e})") from e
            raise
        finally:
            if b:
                b.close()
    raise FillError("kein Backend verfügbar")
