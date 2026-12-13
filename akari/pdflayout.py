"""Seitenanalyse für Claude: Textzeilen, Schreiblinien, Kästchen und Tabellenzellen mit PDF-Koordinaten,
dazu Seitenbilder mit eingezeichnetem Koordinatenraster."""
from __future__ import annotations

import pymupdf

BOXES = set("☐□❑▢◻○◯")
MAX_ITEMS = 400  # pro Kategorie und Seite


def _f(v: float) -> str:
    return f"{v:.0f}"


def _merge(segs: set) -> list:
    """Gestückelte Segmente (pro Tabellenzelle) auf gleicher Höhe zu durchgehenden Linien verbinden."""
    out = []
    for pos, a, b in sorted(segs):
        if out and abs(out[-1][0] - pos) <= 1 and a <= out[-1][2] + 2:
            out[-1][2] = max(out[-1][2], b)
        else:
            out.append([pos, a, b])
    return [tuple(x) for x in out]


def page_layout(page: pymupdf.Page) -> str:
    w, h = page.rect.width, page.rect.height
    # get_text/get_drawings liefern ungedrehte Koordinaten → auf die angezeigte (gedrehte) Seite umrechnen,
    # damit sie zu Seitenbild und Renderer passen
    m = page.rotation_matrix
    out = [f"=== Seite {page.number + 1} (Breite {_f(w)} pt, Höhe {_f(h)} pt; Ursprung oben links, y wächst nach unten)"]

    lines, uruns, boxes = [], [], []
    for b in page.get_text("rawdict")["blocks"]:
        for ln in b.get("lines", []):
            chars = [dict(c, bbox=tuple(pymupdf.Rect(c["bbox"]) * m)) for s in ln["spans"] for c in s["chars"]]
            text = "".join(c["c"] for c in chars)
            if not text.strip():
                continue
            size = ln["spans"][0]["size"]
            base = (pymupdf.Point(ln["spans"][0]["origin"]) * m).y
            # Unterstrich-Läufe (Lückentext/Schreiblinien aus Zeichen)
            run = []
            for c in chars + [None]:
                if c is not None and c["c"] in "_…." and (c["c"] == "_" or run):
                    run.append(c)
                    continue
                if len([x for x in run if x["c"] == "_"]) >= 5 or len(run) >= 12:
                    uruns.append((run[0]["bbox"][0], run[-1]["bbox"][2], base))
                run = []
            for c in chars:
                if c["c"] in BOXES:
                    x0, y0, x1, y1 = c["bbox"]
                    boxes.append(((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0))
            shown = text.replace("_" * 5, "").strip() or "[Schreiblinie aus _]"
            x0, y0, x1, y1 = pymupdf.Rect(ln["bbox"]) * m
            lines.append(f"T {_f(x0)},{_f(y0)},{_f(x1)},{_f(y1)} base={_f(base)} sz={size:.1f}: {shown[:160]}")

    hl, vl, rects = set(), set(), set()
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                p1, p2 = it[1] * m, it[2] * m
                if abs(p1.y - p2.y) < 1 and abs(p1.x - p2.x) > 3:
                    hl.add((round(p1.y), round(min(p1.x, p2.x)), round(max(p1.x, p2.x))))
                elif abs(p1.x - p2.x) < 1 and abs(p1.y - p2.y) > 3:
                    vl.add((round(p1.x), round(min(p1.y, p2.y)), round(max(p1.y, p2.y))))
            elif it[0] == "re":
                r = it[1] * m
                if r.height < 3 and r.width > 3:      # flaches Rechteck = waagerechte Linie (Word-Tabellen)
                    hl.add((round((r.y0 + r.y1) / 2), round(r.x0), round(r.x1)))
                elif r.width < 3 and r.height > 3:    # schmales Rechteck = senkrechte Linie
                    vl.add((round((r.x0 + r.x1) / 2), round(r.y0), round(r.y1)))
                elif r.width > 6 and r.height > 6 and not (r.width > w * 0.95 and r.height > h * 0.95):
                    if r.width < 16 and r.height < 16 and abs(r.width - r.height) < 3:
                        boxes.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, r.width))
                    else:
                        rects.add((round(r.x0), round(r.y0), round(r.x1), round(r.y1)))
            elif it[0] == "qu":
                r = it[1].rect * m
                if r.width > 16 or r.height > 16:
                    rects.add((round(r.x0), round(r.y0), round(r.x1), round(r.y1)))

    hl = {x for x in _merge(hl) if x[2] - x[1] > 25}
    vl = {x for x in _merge(vl) if x[2] - x[1] > 12}
    out += lines[:MAX_ITEMS]
    if uruns:
        out.append("Unterstrich-Lücken (x0-x1 @ Grundlinie y):")
        out += [f"U {_f(a)}-{_f(b)} @y={_f(y)}" for a, b, y in uruns[:MAX_ITEMS]]
    if hl:
        out.append("Waagerechte Linien (y: x0-x1) – oft Schreiblinien oder Tabellengitter:")
        out += [f"H y={y}: {a}-{b}" for y, a, b in sorted(hl)[:MAX_ITEMS]]
    if vl:
        out.append("Senkrechte Linien (x: y0-y1):")
        out += [f"V x={x}: {a}-{b}" for x, a, b in sorted(vl)[:MAX_ITEMS]]
    if rects:
        out.append("Rechtecke/Kästen/Zellen (x0,y0,x1,y1):")
        out += [f"R {a},{b},{c},{d}" for a, b, c, d in sorted(rects, key=lambda r: (r[1], r[0]))[:MAX_ITEMS]]
    if boxes:
        out.append("Ankreuzkästchen (Mitte x,y; Größe):")
        out += [f"B {_f(x)},{_f(y)} s={_f(s)}" for x, y, s in sorted(boxes, key=lambda b: (round(b[1]), b[0]))[:MAX_ITEMS]]
    return "\n".join(out)


def page_png(doc: pymupdf.Document, index: int, dpi: int = 100, grid: bool = True) -> bytes:
    """Seite als PNG; mit grid=True ein rotes 50-pt-Raster mit Koordinatenbeschriftung (in PDF-Punkten)."""
    with pymupdf.open() as tmp:
        tmp.insert_pdf(doc, from_page=index, to_page=index)
        pg = tmp[0]
        pg.remove_rotation()  # gleiche Koordinaten wie Layoutliste und Renderer
        if grid:
            w, h = pg.rect.width, pg.rect.height
            sh = pg.new_shape()
            for x in range(0, int(w) + 1, 50):
                sh.draw_line((x, 0), (x, h))
            for y in range(0, int(h) + 1, 50):
                sh.draw_line((0, y), (w, y))
            sh.finish(color=(1, 0, 0), width=0.3, stroke_opacity=0.45)
            sh.commit()
            for x in range(50, int(w), 100):
                pg.insert_text((x + 1, 7), str(x), fontsize=6, color=(0.85, 0, 0))
            for y in range(50, int(h), 50):
                pg.insert_text((1, y - 1), str(y), fontsize=6, color=(0.85, 0, 0))
        return pg.get_pixmap(dpi=dpi).tobytes("png")
