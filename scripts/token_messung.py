"""Token-Messung: füllt ein PDF mit dem aktuellen Code aus und schreibt den Verbrauch pro Claude-Aufruf als JSON.

Aufruf:
    python scripts/token_messung.py blatt.pdf --out messung.json [--pdf ausgefuellt.pdf] [--backend abo|api]

Beim Abo-Backend (`claude -p`) kommen zusätzlich Kosten-Äquivalent (USD), Turns und Dauer aus der
Claude-Code-Antwort dazu. Die Antworten (items/appendix/notes) landen mit im JSON, damit man zwei Läufe
vergleichen kann.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from akari import claude_fill  # noqa: E402
from akari.claude_fill import FillResult, Filler  # noqa: E402

KEYS = ("input", "output", "cache_read", "cache_write")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("pdf")
    ap.add_argument("--out", required=True, help="JSON-Datei für das Messergebnis")
    ap.add_argument("--pdf-out", dest="pdf_out", help="ausgefülltes PDF (Standard: neben --out)")
    ap.add_argument("--backend", default="abo", choices=["abo", "api"])
    a = ap.parse_args()

    calls: list[dict] = []
    label = {"step": "?"}
    extra: dict = {}

    orig_add = FillResult.add_usage

    def add_usage(self, u):
        before = dict(self.usage)
        orig_add(self, u)
        calls.append({"step": label["step"], **{k: self.usage[k] - before[k] for k in KEYS}, **extra})
        extra.clear()

    FillResult.add_usage = add_usage

    orig_run = subprocess.run
    session_cost = {"usd": 0.0}

    def run(cmd, *args, **kw):  # Zusatzinfos aus der Claude-Code-Antwort mitnehmen
        t = time.time()
        p = orig_run(cmd, *args, **kw)
        extra["sekunden"] = round(time.time() - t, 1)
        d = {}
        for line in (p.stdout or "").splitlines():  # stream-json: die letzte "result"-Zeile zählt
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "result":
                d = ev
        # usage gilt pro Aufruf, total_cost_usd aber für die ganze (mit --resume fortgesetzte) Sitzung
        cost = d.get("total_cost_usd") or 0.0
        prev = session_cost["usd"] if "--resume" in cmd else 0.0
        session_cost["usd"] = cost
        extra.update(cost_usd=round(cost - prev, 4), turns=d.get("num_turns"))
        return p

    claude_fill.subprocess.run = run

    for name in ("plan", "review"):
        for cls in (claude_fill.ApiBackend, claude_fill.AboBackend):
            orig = getattr(cls, name)

            def wrapped(self, *args, _orig=orig, _name=name, **kw):
                label["step"] = _name if _name == "plan" else f"review{sum(c['step'].startswith('review') for c in calls) + 1}"
                return _orig(self, *args, **kw)

            setattr(cls, name, wrapped)

    out = Path(a.out)
    dst = Path(a.pdf_out) if a.pdf_out else out.with_suffix(".pdf")
    t0 = time.time()
    res = Filler(log=lambda m: print(m, file=sys.stderr), backend=a.backend).fill(a.pdf, str(dst), Path(a.pdf).name)
    total = {k: sum(c[k] for c in calls) for k in KEYS}
    total["summe"] = sum(total.values())
    if any(c.get("cost_usd") is not None for c in calls):
        total["cost_usd"] = round(sum(c.get("cost_usd") or 0 for c in calls), 4)
    data = {
        "datei": Path(a.pdf).name, "backend": a.backend, "sekunden": round(time.time() - t0, 1),
        "aufrufe": calls, "gesamt": total, "runden": res.rounds, "is_worksheet": res.is_worksheet,
        "notes": res.notes, "items": [it.model_dump() for it in res.items],
        "appendix": [x.model_dump() for x in res.appendix],
    }
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
