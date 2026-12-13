"""Schreibt Claudes Antworten als blaue Überlagerung ins Original-PDF (Original bleibt unverändert)."""
from __future__ import annotations

from typing import Literal

import pymupdf
from pydantic import BaseModel

from . import config as C


class Item(BaseModel):
    page: int                      # 1-basiert
    kind: Literal["text", "lines", "cross", "circle", "line"]
    x0: float
    y0: float
    x1: float
    y1: float
    text: str = ""
    font_size: float = 9
    align: Literal["left", "center"] = "left"
    line_spacing: float = 0       # nur 'lines': Abstand der Schreiblinien


class Appendix(BaseModel):
    title: str
    text: str


def _fonts(bold=False, mono=False):
    path = C.FONT_MONO if mono else (C.FONT_BOLD if bold else C.FONT_REG)
    if path:
        return ("djm" if mono else "djb" if bold else "djr"), path
    return ("cour" if mono else "hebo" if bold else "helv"), None


def _measure(text: str, size: float) -> float:
    f = pymupdf.Font(fontfile=C.FONT_REG) if C.FONT_REG else pymupdf.Font("helv")
    return f.text_length(text, size)


def _wrap(text: str, width: float, size: float) -> list[str]:
    lines = []
    for para in text.split("\n"):
        cur = ""
        for w in para.split(" "):
            cand = (cur + " " + w).strip()
            if not cur or _measure(cand, size) <= width:
                cur = cand
            else:
                lines.append(cur); cur = w
        lines.append(cur)
    return lines


class Renderer:
    def __init__(self, src: str):
        self.doc = pymupdf.open(src)
        try:
            for pg in self.doc:
                pg.wrap_contents()
                if pg.rotation:  # Drehung in den Inhalt übernehmen → Koordinaten wie Layoutliste/Seitenbild
                    pg.remove_rotation()
        except Exception:
            self.doc.close()
            raise
        self.problems: list[str] = []

    def _box(self, page, r: pymupdf.Rect, text: str, size: float, align: int):
        fn, ff = _fonts()
        s = size
        while True:
            rc = page.insert_textbox(r, text, fontsize=s, fontname=fn, fontfile=ff, color=C.BLUE, align=align, lineheight=1.15)
            if rc >= 0 or s <= 5:
                break
            s = round(s - 0.5, 1)
        if rc < 0:
            self.problems.append(f"S.{page.number + 1}: Text passt nicht in Kasten: {text[:40]!r}")

    def _lines(self, page, it: Item):
        sp = it.line_spacing or max(12.0, it.font_size * 1.6)
        n = max(1, round((it.y1 - it.y0) / sp) + 1)
        width = it.x1 - it.x0
        s = it.font_size
        while True:
            lines = _wrap(it.text, width, s)
            if len(lines) <= n or s <= 6:
                break
            s = round(s - 0.25, 2)
        if len(lines) > n:
            self.problems.append(f"S.{page.number + 1}: {len(lines) - n} Zeile(n) über die Schreiblinien hinaus")
        fn, ff = _fonts()
        for i, ln in enumerate(lines):
            page.insert_text((it.x0 + 1, it.y0 + i * sp - 2.2), ln, fontsize=s, fontname=fn, fontfile=ff, color=C.BLUE)

    def apply(self, items: list[Item]):
        for it in items:
            if not 1 <= it.page <= len(self.doc):
                self.problems.append(f"Seite {it.page} gibt es nicht")
                continue
            page = self.doc[it.page - 1]
            r = pymupdf.Rect(min(it.x0, it.x1), min(it.y0, it.y1), max(it.x0, it.x1), max(it.y0, it.y1))
            if it.kind == "text":
                if r.height < it.font_size * 1.2:  # zu flach → nach oben aufziehen
                    r.y0 = r.y1 - it.font_size * 1.35
                else:  # kurze Einträge in mäßig hohen Zellen vertikal zentrieren
                    need = len(_wrap(it.text, r.width - 2, it.font_size)) * it.font_size * 1.15 + 2
                    if need < r.height < 60:
                        r.y0 += (r.height - need) / 2
                self._box(page, r, it.text, it.font_size, 1 if it.align == "center" else 0)
            elif it.kind == "lines":
                self._lines(page, it)
            elif it.kind == "cross":
                cx, cy = (it.x0 + it.x1) / 2, (it.y0 + it.y1) / 2
                d = max(3.0, min(r.width, r.height, 14) / 2)
                sh = page.new_shape()
                sh.draw_line((cx - d, cy - d), (cx + d, cy + d))
                sh.draw_line((cx - d, cy + d), (cx + d, cy - d))
                sh.finish(color=C.BLUE, width=1.5); sh.commit()
            elif it.kind == "circle":
                sh = page.new_shape(); sh.draw_oval(r); sh.finish(color=C.BLUE, width=1.2); sh.commit()
            elif it.kind == "line":
                sh = page.new_shape(); sh.draw_line((it.x0, it.y0), (it.x1, it.y1)); sh.finish(color=C.BLUE, width=1.2); sh.commit()

    def append_pages(self, appendix: list[Appendix]):
        if not appendix:
            return
        w, h = self.doc[0].rect.width, self.doc[0].rect.height
        fb, fbf = _fonts(bold=True)
        fr, frf = _fonts()
        for ap in appendix:
            p = self.doc.new_page(width=w, height=h)
            p.insert_text((60, 60), ap.title, fontsize=13, fontname=fb, fontfile=fbf)
            y, s = 82, 9.5
            for para in ap.text.split("\n"):
                for ln in (_wrap(para, w - 120, s) if para else [""]):
                    if y > h - 50:
                        p = self.doc.new_page(width=w, height=h); y = 60
                    p.insert_text((60, y), ln, fontsize=s, fontname=fr, fontfile=frf, color=C.BLUE)
                    y += s * 1.4


def render(src: str, dst: str, items: list[Item], appendix: list[Appendix]) -> list[str]:
    r = Renderer(src)
    try:
        r.apply(items)
        r.append_pages(appendix)
        r.doc.save(dst, garbage=3, deflate=True)
    finally:
        r.doc.close()
    return r.problems
