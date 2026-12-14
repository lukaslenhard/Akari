const $ = s => document.querySelector(s);
const STATUS = { ausgefuellt: "ausgefüllt", neu: "neu", warteschlange: "wartet", in_arbeit: "Claude arbeitet …", fehler: "Fehler",
  bestand: "offen", kein_arbeitsblatt: "kein Arbeitsblatt", entpackt: "entpackt", nur_original: "offen", einsortiert: "einsortiert" };
const ICON = { pdf: "📄", doc: "📝", docx: "📝", odt: "📝", rtf: "📝", ppt: "📊", pptx: "📊", odp: "📊", xls: "📈", xlsx: "📈", ods: "📈",
  jpg: "🖼️", jpeg: "🖼️", png: "🖼️", gif: "🖼️", webp: "🖼️", ordner: "📁", zip: "🗜️", txt: "🗒️", md: "🗒️", pkt: "🧩" };
let ARTEN = { arbeitsblatt: "Arbeitsblatt", skript: "Skript", material: "Material" };
let ME = null, data = null, sel = localStorage.getItem("ak_sel"), search = "";
let closed = new Set(JSON.parse(localStorage.getItem("ak_closed") || "[]"));
let layout = localStorage.getItem("ak_layout") || "kacheln";
let zfBusy = new Set();   // rel von Themen/Fächern, deren Zusammenfassung gerade entsteht
let current = null, view = null, zoom = +(localStorage.getItem("ak_zoom") || 860), showSol = true;

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v; else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
}
const enc = rel => rel.split("/").map(encodeURIComponent).join("/");
async function api(path, opts) {
  const r = await fetch(path, opts);
  if (r.status === 401) { location.href = "/login"; throw new Error("login"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
function toast(msg, action) {   // action: [Beschriftung, Funktion] – z. B. Rückgängig
  const t = $("#toast"); t.replaceChildren(msg);
  if (action) t.append(el("button", { class: "btn xs primary", onclick: () => { t.style.display = "none"; action[1](); } }, action[0]));
  t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => t.style.display = "none", action ? 9000 : 3500);
}
const display = n => (n || "").replace(/^\d{2,3}_/, "").replace(/_/g, " ");
document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => b.closest(".modal").classList.remove("show"));
document.querySelectorAll(".modal").forEach(m => m.addEventListener("mousedown", e => { if (e.target === m) m.classList.remove("show"); }));

// ------------------------------------------------ Hotaru-Farben live nachladen
// nur übernehmen, wenn sich etwas geändert hat – ein neu geladenes Stylesheet ließe die Seite kurz weiß aufblitzen
let themeText = null, logoText = null;
async function syncTheme() {
  try {
    const css = await (await fetch("/theme.css", { cache: "no-store" })).text();
    if (themeText !== null && css !== themeText) {
      let s = $("#themeLive"); if (!s) { s = document.createElement("style"); s.id = "themeLive"; document.head.append(s); }
      s.textContent = css;
    }
    themeText = css;
    const svg = await (await fetch("/logo.svg", { cache: "no-store" })).text();
    if (logoText !== null && svg !== logoText) $("#logo").src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    logoText = svg;
  } catch {}
}
syncTheme(); setInterval(syncTheme, 30000);

// ------------------------------------------------ Übersicht
async function loadTree() {
  data = await api("/api/tree");
  ARTEN = data.arten || ARTEN;
  if (!sel || !findFach(sel)) sel = data.faecher[0] ? data.faecher[0].name : null;
  renderNav(); renderList();
}
const findFach = n => data && data.faecher.find(f => f.name === n);
const isOpen = d => d.status === "in_arbeit" || d.status === "warteschlange" || d.status === "fehler" || (d.art === "arbeitsblatt" && !d.filled && d.fillable && d.status === "neu");
const fachName = n => (n || "").replace(/_/g, " ");
const fachDot = f => el("span", { class: "fdot", style: f && f.farbe ? `--f:${f.farbe}` : null });
function renderNav() {
  const nav = $("#nav");
  nav.replaceChildren(el("h2", {}, "Fächer", el("button", { class: "navcfg", title: "Fächer verwalten", onclick: () => openFaecher() }, "⚙")));
  for (const f of data.faecher) {
    const files = f.themen.flatMap(t => t.dateien), open = files.filter(isOpen).length;
    nav.append(el("button", { class: f.name === sel ? "sel" : "", title: f.titel ? `${fachName(f.name)} – ${f.titel}` : null,
      onclick: () => { sel = f.name; localStorage.setItem("ak_sel", sel); renderNav(); renderList(); } },
      fachDot(f), el("span", { class: "fn" }, fachName(f.name), f.titel ? el("small", {}, f.titel) : null),
      open ? el("span", { class: "badge" }, String(open)) : null,
      el("span", { class: "count" }, `${f.themen.filter(t => t.sortiert).length}`)));
  }
  if (!data.faecher.length) nav.append(el("div", { class: "muted small", style: "padding:6px 10px" }, "Noch keine Fächer"));
}
function toggleTopic(k) { closed.has(k) ? closed.delete(k) : closed.add(k); localStorage.setItem("ak_closed", JSON.stringify([...closed])); renderList(); }
function renderList() {
  const box = $("#list"), keep = box.scrollTop; box.replaceChildren();
  const f = sel && findFach(sel);
  if (!f) { box.append(el("div", { class: "empty" }, "Noch keine Dateien")); return; }
  const q = search.trim().toLowerCase();
  const inp = el("input", { type: "search", placeholder: "Suchen …", value: search, oninput: e => { search = e.target.value; renderList(); const i = $("#list input[type=search]"); i.focus(); i.setSelectionRange(search.length, search.length); } });
  const nFiles = f.themen.reduce((a, t) => a + t.dateien.length, 0);
  box.append(el("div", { class: "fachhead" }, el("h2", {}, fachDot(f), fachName(f.name), f.titel ? el("span", { class: "ftitel" }, f.titel) : null),
    el("span", { class: "muted small" }, `${f.themen.filter(t => t.sortiert).length} Themen · ${nFiles} Dateien`),
    zfButton(f.rel || f.name, (f.themen.find(t => t.name === "00_Zusammenfassung")?.dateien || []).some(d => d.zusammenfassung), "Fach zusammenfassen", `das ganze Fach ${f.name.replace(/_/g, " ")}`),
    el("span", { class: "spacer" }),
    el("div", { class: "vtoggle", role: "group", "aria-label": "Ansicht" },
      ...[["kacheln", "▦ Kacheln"], ["liste", "☰ Liste"]].map(([k, label]) => el("button", { class: layout === k ? "on" : "", "aria-pressed": String(layout === k),
        onclick: () => { layout = k; localStorage.setItem("ak_layout", k); renderList(); } }, label))),
    inp));
  const tiles = layout === "kacheln", grid = el("div", { class: "topics" + (tiles ? " tiles" : "") });
  box.append(grid);
  let shown = 0;
  for (const t of f.themen) {
    const files = q ? t.dateien.filter(d => (d.name + " " + t.titel).toLowerCase().includes(q)) : t.dateien;
    if (!files.length) continue;
    shown++;
    const isClosed = closed.has(t.rel) && !q;
    const cnt = Object.keys(ARTEN).map(a => [a, files.filter(d => d.art === a).length]).filter(x => x[1]);
    grid.append(el("div", { class: "topic" + (isClosed ? " closed" : "") },
      el("div", { class: "thead", onclick: () => toggleTopic(t.rel) },
        el("span", { class: "nr" }, t.nr != null ? String(t.nr).padStart(2, "0") : "–"), el("span", { class: "tt" }, t.titel),
        t.lehrjahr ? el("span", { class: "lj" }, `${t.lehrjahr}. Lehrjahr`) : null, el("span", { class: "spacer" }),
        t.sortiert && t.name !== "00_Zusammenfassung" ? zfButton(t.rel, t.dateien.some(d => d.zusammenfassung), "Zusammenfassen", `das Thema „${t.titel}“`) : null,
        t.sortiert && t.name !== "00_Zusammenfassung" ? el("button", { class: "btn xs zfbtn", title: "Präsentation zu diesem Thema mit Claude erstellen",
          onclick: e => { e.stopPropagation(); openPraesi(t, f); } }, "◧ Präsentation") : null,
        ...cnt.map(([a, n]) => el("span", { class: "art " + a }, `${n} ${n !== 1 ? { arbeitsblatt: "Arbeitsblätter", skript: "Skripte", material: "Material" }[a] : ARTEN[a]}`)),
        el("span", { class: "muted" }, isClosed ? "▸" : "▾")),
      el("div", { class: "tbody" }, tiles ? el("div", { class: "ftiles" }, ...files.map(d => fileTile(d, t, f))) : files.map(d => fileRow(d, t, f)))));
  }
  if (!shown) box.append(el("div", { class: "empty" }, q ? "Nichts gefunden." : "Dieses Fach ist leer."));
  box.scrollTop = keep;
}
function zfButton(rel, exists, label, what) {
  const busy = zfBusy.has(rel);
  return el("button", { class: "btn xs zfbtn", disabled: busy, title: busy ? "Zusammenfassung wird erstellt …"
      : (exists ? `Zusammenfassung für ${what} neu erstellen (alte Version wird gesichert)` : `Claude fasst ${what} als Lern-PDF zusammen`),
    onclick: e => { e.stopPropagation(); summarize(rel, exists, what); } },
    busy ? [el("span", { class: "spin" }), " läuft …"] : "✦ " + (exists ? label.replace("zusammenfassen", "neu zusammenfassen").replace(/^Zusammenfassen$/, "Neu zusammenfassen") : label));
}
async function summarize(rel, exists, what) {
  if (exists && !confirm(`Zusammenfassung für ${what} neu erstellen? Die bisherige Version wird in .akari/backup gesichert.`)) return;
  try { await post("/api/zusammenfassung", { rel }); zfBusy.add(rel); renderList(); openJobs(); loadJobs(); } catch (e) { toast(e.message); }
}
const zfChip = d => d.zusammenfassung ? el("span", { class: "chip zf" }, "✦ Zusammenfassung") : el("span", { class: "art " + d.art }, ARTEN[d.art]);
async function delFile(d) {
  const what = d.filled && d.original ? `„${d.name}“ löschen?\n\nDie ausgefüllte Version und das leere Original kommen in den Papierkorb (.akari/papierkorb).`
    : `„${d.name}“ löschen?\n\n${d.typ === "ordner" ? "Der Ordner" : "Die Datei"} kommt in den Papierkorb (.akari/papierkorb).`;
  if (!confirm(what)) return;
  try {
    const r = await post("/api/loeschen", { rel: d.filled || d.rel });
    if (current && current.key === (d.filled || d.rel)) $("#vClose").click();
    await loadTree();
    toast(`„${d.name}“ gelöscht`, ["Rückgängig", async () => {
      try { await post("/api/wiederherstellen", { id: r.id }); await loadTree(); toast(`„${d.name}“ wiederhergestellt`); } catch (e) { toast(e.message); }
    }]);
  } catch (e) { toast(e.message); }
}
const canFill = d => d.art === "arbeitsblatt" && !d.filled && d.original && d.fillable && !["in_arbeit", "warteschlange"].includes(d.status);
function fileTile(d, t, f) {
  const key = d.filled || d.rel, active = current && current.key === key;
  const icon = d.typ === "ordner" ? "📁" : ICON[d.typ] || "📎";
  const pv = el("div", { class: "pv" });
  if (d.viewable || d.filled) {   // Vorschau der ersten Seite (zwischengespeichert)
    const img = el("img", { loading: "lazy", alt: "", src: `/render?rel=${encodeURIComponent(d.filled || d.rel)}&p=0&w=${devicePixelRatio > 1.2 ? 500 : 300}` });
    img.onerror = () => img.replaceWith(icon);
    pv.append(img);
  } else pv.append(icon);
  pv.append(d.nr != null ? el("span", { class: "rn" }, String(d.nr).padStart(2, "0")) : "",
    d.filled ? el("span", { class: "done", title: "Ausgefüllt" }, "✅") : "",
    el("button", { class: "btn xs edit", title: "Fach, Thema, Art oder Titel ändern", onclick: e => { e.stopPropagation(); openEditor(d, t, f); } }, "✎"),
    el("button", { class: "btn xs del danger", title: "Löschen (Papierkorb)", onclick: e => { e.stopPropagation(); delFile(d); } }, "🗑"));
  const showStatus = !d.filled && (d.art === "arbeitsblatt" || ["in_arbeit", "warteschlange", "fehler"].includes(d.status));
  const note = d.note ? d.note + (d.kosten === "Abo" ? " · über das Abo" : d.kosten ? " · ≈ " + d.kosten : "") : "";
  return el("div", { class: "tile" + (active ? " active" : ""), title: d.name + (note ? "\n" + note : ""), onclick: () => openFile(d) },
    pv, el("div", { class: "nm" }, d.name),
    el("div", { class: "meta" }, zfChip(d),
      showStatus ? el("span", { class: "chip s-" + d.status }, STATUS[d.status] || d.status) : null),
    canFill(d) ? el("button", { class: "btn xs primary", onclick: e => { e.stopPropagation(); fill(d.original, false); } }, "Ausfüllen") : null);
}
function fileRow(d, t, f) {
  const key = d.filled || d.rel, active = current && current.key === key;
  const acts = [];
  const fillBtn = canFill(d)
    ? el("button", { class: "btn xs primary", onclick: e => { e.stopPropagation(); fill(d.original, false); } }, "Ausfüllen") : null;
  acts.push(el("button", { class: "btn xs", title: "Fach, Thema, Art oder Titel ändern", onclick: e => { e.stopPropagation(); openEditor(d, t, f); } }, "✎"),
    el("button", { class: "btn xs danger", title: "Löschen (Papierkorb)", onclick: e => { e.stopPropagation(); delFile(d); } }, "🗑"));
  const showStatus = d.art === "arbeitsblatt" || ["in_arbeit", "warteschlange", "fehler"].includes(d.status);
  const note = d.note ? d.note + (d.kosten === "Abo" ? " · über das Abo" : d.kosten ? " · ≈ " + d.kosten : "") : null;
  return el("div", { class: "row" + (active ? " active" : ""), onclick: () => openFile(d) },
    el("span", { class: "rn" }, d.nr != null ? String(d.nr).padStart(2, "0") : ""),
    el("span", {}, d.filled ? "✅" : ICON[d.typ] || "📎"), el("span", { class: "nm" }, d.name),
    zfChip(d),
    showStatus ? el("span", { class: "chip s-" + d.status }, STATUS[d.status] || d.status) : null,
    fillBtn, el("span", { class: "acts" + (d.status === "fehler" ? " show" : "") }, ...acts),
    note && active ? el("div", { class: "note" }, note) : null);
}

// ------------------------------------------------ Viewer
function openFile(d) {
  if (!d.viewable && !d.filled) { window.open("/files/" + enc(d.rel), "_blank"); return; }
  current = { key: d.filled || d.rel, name: d.name, rel: d.filled || d.rel, doc: d }; showSol = true; openView();
}
async function openView() {
  $("#main").classList.remove("noview"); renderList();
  const d = current.doc;
  $("#viewTitle").textContent = current.name;
  $("#openRaw").href = "/files/" + enc(current.rel);
  $("#refill").style.display = d.art === "arbeitsblatt" && d.original && d.fillable !== false ? "" : "none";
  $("#refill").textContent = d.filled ? "Neu ausfüllen" : "Ausfüllen";
  $("#vTalk").style.display = ["pptx", "odp", "ppt"].includes(d.typ) ? "" : "none";
  $("#vPresent").style.display = "none";
  $("#pages").replaceChildren(el("div", { class: "msg" }, el("span", { class: "spin" }), " Lade …"));
  try { view = await api("/api/view?rel=" + encodeURIComponent(current.rel)); }
  catch (e) { $("#pages").replaceChildren(el("div", { class: "msg" }, e.message)); view = null; return; }
  const sw = $("#solSwitch"), can = !!view.original;
  sw.style.display = d.filled ? "" : "none";
  sw.classList.toggle("dis", !can); $("#solToggle").disabled = !can; $("#solToggle").checked = showSol || !can;
  sw.title = can ? "Lösungen ein- oder ausblenden" : "Kein leeres Original vorhanden";
  $("#vPresent").style.display = view.kind === "pdf" ? "" : "none";
  renderPages();
}
function renderPages() {
  const pg = $("#pages"); pg.replaceChildren();
  if (!view) return;
  if (view.kind === "image") { pg.append(el("img", { src: "/files/" + enc(view.rel), style: `width:${zoom}px` })); return; }
  if (view.kind !== "pdf") { pg.append(el("div", { class: "msg" }, "Für diesen Dateityp gibt es keine Vorschau – „Öffnen“ lädt die Datei.")); return; }
  const blank = view.original && !$("#solToggle").checked;
  const src = blank ? view.original : view.rel, sizes = blank ? view.orig_pages : view.pages;
  sizes.forEach(([w, h], i) => pg.append(
    el("img", { loading: "lazy", src: `/render?rel=${encodeURIComponent(src)}&p=${i}&w=${Math.round(zoom * devicePixelRatio)}`, style: `width:${zoom}px;aspect-ratio:${w}/${h}`, alt: `Seite ${i + 1}` }),
    el("div", { class: "lbl" }, `Seite ${i + 1} / ${sizes.length}`)));
  if (blank && view.pages.length > view.orig_pages.length)
    pg.append(el("div", { class: "msg" }, `${view.pages.length - view.orig_pages.length} Lösungsblatt-Seite(n) ausgeblendet`));
}
$("#solToggle").onchange = e => { showSol = e.target.checked; const y = $("#pages").scrollTop; renderPages(); $("#pages").scrollTop = y; };
$("#zoomIn").onclick = () => { zoom = Math.min(1800, zoom + 140); localStorage.setItem("ak_zoom", zoom); renderPages(); };
$("#zoomOut").onclick = () => { zoom = Math.max(300, zoom - 140); localStorage.setItem("ak_zoom", zoom); renderPages(); };
$("#vClose").onclick = () => { current = null; view = null; $("#main").classList.add("noview"); $("#pages").replaceChildren(); renderList(); };
$("#refill").onclick = () => current && fill(current.doc.original, !!current.doc.filled);
$("#vDel").onclick = () => current && delFile(current.doc);
$("#vPresent").onclick = () => view && view.kind === "pdf" && present(view.rel, view.pages, current.name);
$("#vTask").onclick = () => current && openTask(null, { fach: sel, datei: current.rel, titel: "" });
$("#vTalk").onclick = async () => {
  if (!current || !confirm(`Claude bereitet den Vortrag zu „${current.name}“ vor (Stichpunkte und Sprechtext je Folie, mögliche Rückfragen, Tipps).\n\nDas Ergebnis landet als PDF neben der Präsentation.`)) return;
  try { await post("/api/vortrag", { rel: current.rel }); openJobs(); loadJobs(); } catch (e) { toast(e.message); }
};
$("#vEdit").onclick = () => { if (!current) return; const f = findFach(sel); const t = f && f.themen.find(t => t.dateien.includes(current.doc)); openEditor(current.doc, t, f); };
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("#present").classList.contains("show")) { const m = document.querySelector(".modal.show"); if (m) m.classList.remove("show"); else if (current) $("#vClose").click(); } });

async function fill(rel, existing) {
  if (existing && !confirm("Neu ausfüllen? Die bisherige Version wird in .akari/backup gesichert.")) return;
  try { await post("/api/fill", { rel }); openJobs(); refresh(); } catch (e) { toast(e.message); }
}

// ------------------------------------------------ Formular Fach/Thema/Art/Titel (Drop-Fenster und Bearbeiten)
const NEW = "__neu__";
function wahlForm(w, onChange) {
  // w: {fach, fach_neu, thema, thema_neu, art, titel, lehrjahr}
  const faecher = data ? data.faecher : [];
  const fachSel = el("select", {}), fachNew = el("input", { type: "text", placeholder: "Name des neuen Fachs" });
  const themaSel = el("select", {}), themaNew = el("input", { type: "text", placeholder: "Name des neuen Themas" });
  const ljSel = el("select", {}, el("option", { value: "" }, "–"), ...[1, 2, 3, 4].map(n => el("option", { value: String(n) }, `${n}. Lehrjahr`)));
  const titel = el("input", { type: "text", value: w.titel || "" });
  const seg = el("div", { class: "seg" }, ...Object.entries(ARTEN).map(([k, v]) => el("button", { type: "button", "data-v": k, onclick: () => { w.art = k; sync(); onChange(); } }, v)));
  function fillFach() {
    const known = faecher.some(f => f.name === w.fach);
    fachSel.replaceChildren(...faecher.map(f => el("option", { value: f.name }, fachName(f.name) + (f.titel ? ` – ${f.titel}` : ""))), el("option", { value: NEW }, "＋ Neues Fach anlegen …"));
    fachSel.value = known && !w.fach_neu ? w.fach : NEW;
    if (fachSel.value === NEW) fachNew.value = w.fach || "";
  }
  function fillThema() {
    const f = faecher.find(f => f.name === w.fach && !w.fach_neu);
    const ts = f ? f.themen.filter(t => t.sortiert) : [];
    const known = ts.some(t => t.name === w.thema);
    themaSel.replaceChildren(...ts.map(t => el("option", { value: t.name }, `${String(t.nr).padStart(2, "0")} · ${t.titel}${t.lehrjahr ? `  (${t.lehrjahr}. LJ)` : ""}`)), el("option", { value: NEW }, "＋ Neues Thema …"));
    themaSel.value = known && !w.thema_neu ? w.thema : NEW;
    if (themaSel.value === NEW) themaNew.value = known ? "" : display(w.thema || "");
  }
  function sync() {
    fachNew.style.display = fachSel.value === NEW ? "" : "none";
    themaNew.style.display = themaSel.value === NEW ? "" : "none";
    ljWrap.style.display = themaSel.value === NEW ? "" : "none";
    seg.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === w.art));
  }
  fachSel.onchange = () => { w.fach_neu = fachSel.value === NEW; w.fach = w.fach_neu ? fachNew.value : fachSel.value; w.thema_neu = true; w.thema = themaNew.value; fillThema(); sync(); onChange(); };
  fachNew.oninput = () => { w.fach = fachNew.value; onChange(); };
  themaSel.onchange = () => { w.thema_neu = themaSel.value === NEW; w.thema = w.thema_neu ? themaNew.value : themaSel.value; sync(); onChange(); };
  themaNew.oninput = () => { w.thema = themaNew.value; onChange(); };
  ljSel.onchange = () => { w.lehrjahr = ljSel.value ? +ljSel.value : null; };
  titel.oninput = () => { w.titel = titel.value; onChange(); };
  if (w.lehrjahr) ljSel.value = String(w.lehrjahr);
  const ljWrap = el("label", {}, "Lehrjahr (neues Thema)", ljSel);
  fillFach(); fillThema(); sync();
  return el("div", { class: "fields" },
    el("label", {}, "Fach", fachSel, fachNew), el("label", {}, "Thema", themaSel, themaNew),
    el("label", {}, "Art", seg), ljWrap,
    el("label", { class: "full" }, "Titel", titel));
}
function destView(z) {
  if (!z || !z.pfad) return el("div", { class: "dest muted" }, "Ziel: bitte Fach, Thema und Titel angeben");
  const parts = z.pfad.split("/");
  return el("div", { class: "dest" }, el("span", { class: "muted" }, "landet in"),
    ...parts.flatMap((p, i) => [i ? el("span", { class: "sep" }, "›") : null, i === parts.length - 1 ? el("b", {}, p) : el("span", {}, p.replace(/_/g, " "))]),
    z.neu_fach ? el("span", { class: "newtag" }, "neues Fach") : null, z.neu_thema ? el("span", { class: "newtag" }, "neues Thema") : null);
}
const wahlBody = w => ({ fach: (w.fach || "").trim(), thema: (w.thema || "").trim(), art: w.art, titel: (w.titel || "").trim(), lehrjahr: w.lehrjahr || null });
function debounce(fn, ms) { let h; return (...a) => { clearTimeout(h); h = setTimeout(() => fn(...a), ms); }; }

// ------------------------------------------------ Drop-Fenster
let items = [], edits = {}, pollH = null;
function openInbox() { $("#inbox").classList.add("show"); loadInbox(); }
$("#addBtn").onclick = openInbox;
$("#dz").onclick = () => $("#files").click();
$("#files").onchange = e => { upload(e.target.files); e.target.value = ""; };
let dragDepth = 0;
document.addEventListener("dragenter", e => { if (![...(e.dataTransfer?.types || [])].includes("Files")) return; e.preventDefault(); dragDepth++; $("#overlay").classList.add("show"); });
document.addEventListener("dragover", e => { if ([...(e.dataTransfer?.types || [])].includes("Files")) e.preventDefault(); });
document.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#overlay").classList.remove("show"); } });
document.addEventListener("drop", e => { e.preventDefault(); dragDepth = 0; $("#overlay").classList.remove("show"); if (e.dataTransfer?.files.length) upload(e.dataTransfer.files); });

// Automatisch einsortieren (Einstellung bleibt im Browser gespeichert, Standard: an)
$("#autoSort").checked = localStorage.getItem("ak_auto") !== "0";
$("#autoSort").onchange = e => localStorage.setItem("ak_auto", e.target.checked ? "1" : "0");
let autoDone = 0, autoRunning = false;
async function pollAuto() {
  const r = await api("/api/neu/log").catch(() => ({ einsortiert: [] }));
  if (r.einsortiert.length) { autoDone += r.einsortiert.length; loadTree().catch(() => {}); }
  const pending = items.filter(i => i.status === "analysiert").length;
  if (autoRunning) {
    $("#inboxInfo").replaceChildren(...(pending ? [el("span", { class: "spin" }), " "] : []),
      `✓ ${autoDone} Datei(en) automatisch einsortiert` + (pending ? ` · ${pending} in Arbeit …` : ""));
    if (!pending) { autoRunning = false; toast(`${autoDone} Datei(en) automatisch einsortiert`);
      if (!items.length) setTimeout(() => $("#inbox").classList.remove("show"), 1500); }
  }
}

// Cloudflare lässt höchstens 100 MB pro Anfrage durch → große Dateien in Stücken hochladen
const CHUNK = 32 * 1024 * 1024;
const uploadId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
async function upload(files) {
  files = [...files];
  if (!files.length) return;
  $("#inbox").classList.add("show");
  const total = files.reduce((n, f) => n + f.size, 0);
  const auto = $("#autoSort").checked;
  if (auto && !autoRunning) { autoRunning = true; autoDone = 0; }
  let done = 0;
  const info = name => $("#inboxInfo").replaceChildren(el("span", { class: "spin" }),
    ` lade hoch: ${name} … ${total ? Math.floor(done / total * 100) : 100} %`);
  try {
    // kleine Dateien gebündelt (jede Anfrage unter CHUNK)
    let batch = [], size = 0;
    const flush = async () => {
      if (!batch.length) return;
      const fd = new FormData(); for (const f of batch) fd.append("files", f);
      if (auto) fd.append("auto", "true");
      info(batch.length === 1 ? batch[0].name : `${batch.length} Dateien`);
      await api("/api/neu", { method: "POST", body: fd });
      done += size; batch = []; size = 0;
    };
    for (const f of files.filter(f => f.size <= CHUNK)) {
      if (size + f.size > CHUNK) await flush();
      batch.push(f); size += f.size;
    }
    await flush();
    // große Dateien Stück für Stück
    for (const f of files.filter(f => f.size > CHUNK)) {
      const id = uploadId(), n = Math.ceil(f.size / CHUNK);
      for (let i = 0; i < n; i++) {
        info(f.name);
        const fd = new FormData();
        fd.append("datei", f.slice(i * CHUNK, (i + 1) * CHUNK), f.name);
        fd.append("id", id); fd.append("index", i); fd.append("total", n); fd.append("name", f.name);
        if (auto) fd.append("auto", "true");
        await api("/api/neu/stueck", { method: "POST", body: fd });
        done += Math.min(CHUNK, f.size - i * CHUNK);
      }
    }
  } catch (e) { toast("Fehler: " + e.message); autoRunning = false; }
  $("#inboxInfo").textContent = "";
  loadInbox();
}
async function loadInbox() {
  items = await api("/api/neu");
  for (const it of items) if (it.vorschlag && !edits[it.id]) edits[it.id] = { ...it.vorschlag, ziel: it.ziel };
  renderCards();
  clearTimeout(pollH);
  if (items.some(i => i.status === "analysiert")) pollH = setTimeout(loadInbox, 1500);
  updateAddBadge();
  if (autoRunning) pollAuto();
}
function updateAddBadge() { $("#addBtn").textContent = items.length ? `＋ Dateien (${items.length})` : "＋ Dateien"; }
function renderCards() {
  const box = $("#cards"), ready = items.filter(i => i.status !== "analysiert");
  $("#allSort").disabled = $("#allFill").disabled = !ready.length;
  $("#inboxFoot").textContent = items.length ? `${items.length} Datei(en) · ${items.length - ready.length} in Analyse` : "";
  // vorhandene Karten behalten (Eingaben nicht verlieren), nur neue/geänderte ersetzen
  const existing = new Map([...box.children].map(c => [c.dataset.id, c]));
  const order = [];
  for (const it of items) {
    let c = existing.get(it.id);
    if (!c || c.dataset.status !== it.status) { const n = card(it); if (c) c.replaceWith(n); c = n; }
    order.push(c);
  }
  box.replaceChildren(...order);
  if (!items.length) box.append(el("div", { class: "empty" }, "Keine offenen Dateien"));
}
function card(it) {
  const icon = ICON[(it.name.split(".").pop() || "").toLowerCase()] || "📄";
  const thumb = el("div", { class: "thumb" }, it.viewable ? el("img", { src: `/api/neu/${it.id}/seite?w=300`, loading: "lazy", onerror: e => e.target.replaceWith(icon) })
    : (it.ordner ? "📁" : icon));
  const top = el("div", { class: "top" }, el("span", { class: "fname" }, it.name));
  const c = el("div", { class: "card", "data-id": it.id, "data-status": it.status }, thumb);
  const body = el("div", {}, top);
  c.append(body);
  if (it.status === "analysiert") {
    top.append(el("span", { class: "muted small" }, el("span", { class: "spin" }), " Claude ordnet ein …"));
    body.append(el("div", { class: "btns" }, el("button", { class: "btn xs danger", onclick: () => discard(it) }, "Verwerfen")));
    return c;
  }
  const w = edits[it.id];
  if (it.status === "fehler") top.append(el("span", { class: "why", style: "color:var(--red)" }, "Kein Vorschlag: " + (it.fehler || "")));
  const dest = el("div", {}, destView(w.ziel));
  const fillBtn = el("button", { class: "btn primary", onclick: () => commit(it, true) }, "Ausfüllen");
  const upd = debounce(async () => {
    try { w.ziel = await post(`/api/neu/${it.id}/vorschau`, wahlBody(w)); } catch (e) { w.ziel = null; }
    dest.replaceChildren(destView(w.ziel));
  }, 250);
  const sync = () => { fillBtn.disabled = !(w.art === "arbeitsblatt" && it.fillable); fillBtn.title = fillBtn.disabled ? "Nur Arbeitsblätter (PDF/Word) werden ausgefüllt" : "Einordnen und Lösungen eintragen lassen"; };
  body.append(wahlForm(w, () => { sync(); upd(); }), el("div", { style: "margin-top:8px" }, dest),
    el("div", { class: "btns" }, el("button", { class: "btn danger", onclick: () => discard(it) }, "Verwerfen"),
      el("button", { class: "btn", onclick: () => commit(it, false) }, "Einordnen"), fillBtn));
  sync();
  if (!w.ziel) upd();
  return c;
}
async function discard(it) { await api(`/api/neu/${it.id}`, { method: "DELETE" }); delete edits[it.id]; loadInbox(); }
async function commit(it, ausfuellen, quiet) {
  const w = edits[it.id];
  try {
    const r = await post(`/api/neu/${it.id}/ablegen`, { ...wahlBody(w), ausfuellen });
    delete edits[it.id];
    if (!quiet) toast((ausfuellen && r.job ? "Eingeordnet – Claude füllt aus: " : "Eingeordnet: ") + r.rel.split("/").map(display).join(" › "));
    sel = w.fach.trim() && findFach(w.fach.trim()) ? w.fach.trim() : sel;
    if (r.job) openJobs();
    return true;
  } catch (e) { toast(`${it.name}: ${e.message}`); return false; }
  finally { if (!quiet) { await refresh(); loadInbox(); } }
}
async function commitAll(fillSheets) {
  let n = 0;
  for (const it of items.filter(i => i.status !== "analysiert"))
    if (await commit(it, fillSheets && edits[it.id].art === "arbeitsblatt" && it.fillable, true)) n++;
  toast(`${n} Datei(en) eingeordnet`); await refresh(); loadInbox();
  if (!items.length) $("#inbox").classList.remove("show");
}
$("#allSort").onclick = () => commitAll(false);
$("#allFill").onclick = () => commitAll(true);

// ------------------------------------------------ Bearbeiten (vorhandene Datei)
let editState = null;
function openEditor(d, t, f) {
  const rel = d.filled || d.rel;
  const w = { fach: f.name, fach_neu: false, thema: t && t.sortiert ? t.name : "", thema_neu: !(t && t.sortiert), art: d.art, titel: d.name, lehrjahr: t && t.lehrjahr };
  editState = { d, w, rel };
  const dest = el("div", {});
  const upd = debounce(async () => {
    try { w.ziel = await post("/api/umordnen/vorschau", { ...wahlBody(w), rel }); } catch (e) { w.ziel = null; }
    dest.replaceChildren(destView(w.ziel));
  }, 250);
  const sync = () => { $("#editFill").style.display = w.art === "arbeitsblatt" && d.original && d.fillable !== false ? "" : "none"; $("#editFill").textContent = d.filled ? "Speichern & neu ausfüllen" : "Speichern & ausfüllen"; };
  $("#editBody").replaceChildren(el("div", { class: "top" }, el("b", {}, d.name), el("div", { class: "muted small" }, rel)),
    wahlForm(w, () => { sync(); upd(); }), dest);
  sync(); upd();
  $("#editor").classList.add("show");
}
async function saveEdit(thenFill) {
  const { d, w, rel } = editState;
  try {
    const r = await post("/api/umordnen", { ...wahlBody(w), rel });
    $("#editor").classList.remove("show");
    sel = w.fach.trim();
    if (current && current.key === (d.filled || d.rel)) $("#vClose").click();
    await refresh();
    toast("Gespeichert: " + r.rel.split("/").map(display).join(" › "));
    if (thenFill) {
      const f = findFach(sel), doc = f && f.themen.flatMap(t => t.dateien).find(x => x.filled === r.rel || x.rel === r.rel);
      if (doc && doc.original) fill(doc.original, false);
    }
  } catch (e) { toast(e.message); }
}
$("#editSave").onclick = () => saveEdit(false);
$("#editFill").onclick = () => saveEdit(true);

// ------------------------------------------------ Konto
$("#userBtn").onclick = e => { e.stopPropagation(); $("#userMenu").classList.toggle("open"); };
document.addEventListener("click", () => $("#userMenu").classList.remove("open"));
$("#mPw").onclick = () => { $("#pwOld").value = $("#pwNew").value = ""; $("#pwMsg").textContent = ""; $("#pwDlg").classList.add("show"); };
$("#pwSave").onclick = async () => {
  try { await post("/api/passwort", { alt: $("#pwOld").value, neu: $("#pwNew").value }); $("#pwDlg").classList.remove("show"); toast("Passwort geändert"); }
  catch (e) { $("#pwMsg").textContent = e.message; }
};
$("#mUsers").onclick = () => { $("#usersDlg").classList.add("show"); loadUsers(); };
async function loadUsers() {
  const us = await api("/api/users");
  $("#userRows").replaceChildren(...us.map(u => el("tr", {},
    el("td", {}, u.name, u.admin ? el("span", { class: "lj", style: "margin-left:6px" }, "Admin") : null), el("td", {}, u.anzeigename),
    el("td", { class: "muted small" }, u.ablage),
    el("td", { style: "text-align:right;white-space:nowrap" },
      el("button", { class: "btn xs", onclick: async () => { const pw = prompt(`Neues Passwort für ${u.name} (min. 8 Zeichen):`); if (!pw) return; try { await post("/api/passwort", { name: u.name, neu: pw }); toast("Passwort gesetzt"); } catch (e) { toast(e.message); } } }, "Passwort"),
      u.name !== ME.name ? el("button", { class: "btn xs danger", onclick: async () => { if (!confirm(`Konto „${u.name}“ löschen? Die Dateien bleiben in ${u.ablage} liegen.`)) return; try { await api(`/api/users/${encodeURIComponent(u.name)}`, { method: "DELETE" }); loadUsers(); } catch (e) { toast(e.message); } } }, "Löschen") : null))));
}
$("#nuAdd").onclick = async () => {
  try {
    await post("/api/users", { name: $("#nuName").value, anzeigename: $("#nuDisp").value, passwort: $("#nuPw").value, admin: $("#nuAdmin").checked });
    $("#nuName").value = $("#nuDisp").value = $("#nuPw").value = ""; $("#nuAdmin").checked = false; $("#nuMsg").textContent = "Konto angelegt."; loadUsers();
  } catch (e) { $("#nuMsg").textContent = e.message; }
};

// ------------------------------------------------ Claude verbinden
$("#mClaude").onclick = () => { $("#claudeDlg").classList.add("show"); $("#clMsg").textContent = ""; loadClaude(); };
function clFlow(on) { $("#clAboFlow").hidden = !on; $("#clAboIdle").hidden = on; if (on) $("#clAboCode").value = ""; }
async function loadClaude() {
  const s = await api("/api/claude");
  const abo = $("#clAboState"), apiS = $("#clApiState");
  abo.textContent = !s.abo ? "Claude Code fehlt" : s.abo_token ? "verbunden" + (s.abo_seit ? " seit " + s.abo_seit : "") : s.abo_login ? "über Claude Code angemeldet" : "nicht verbunden";
  abo.classList.toggle("ok", s.abo && s.abo_login);
  $("#clAboStart").disabled = !s.abo;
  $("#clAboForget").hidden = !s.abo_token;
  apiS.textContent = s.api_key ? "Key …" + s.api_key_ende : s.api ? "über Umgebung angemeldet" : "kein Key";
  apiS.classList.toggle("ok", s.api);
  $("#clApiForget").hidden = !s.api_key;
  loadSettings();
}
$("#clAboStart").onclick = async () => {
  const b = $("#clAboStart"); b.disabled = true; b.textContent = "Starte …"; $("#clMsg").textContent = "";
  try { const r = await post("/api/claude/abo/start", {}); $("#clAboLink").href = r.url; clFlow(true); window.open(r.url, "_blank", "noopener"); $("#clAboCode").focus(); }
  catch (e) { $("#clMsg").textContent = e.message; }
  b.disabled = false; b.textContent = "Mit Claude anmelden";
};
$("#clAboSend").onclick = async () => {
  const b = $("#clAboSend"); b.disabled = true; b.textContent = "Prüfe …"; $("#clMsg").textContent = "";
  try { await post("/api/claude/abo/code", { code: $("#clAboCode").value }); clFlow(false); toast("Claude-Abo verbunden"); loadClaude(); }
  catch (e) { $("#clMsg").textContent = e.message; clFlow(false); }
  b.disabled = false; b.textContent = "Verbinden";
};
$("#clAboCode").onkeydown = e => { if (e.key === "Enter") $("#clAboSend").click(); };
$("#clAboCancel").onclick = async () => { clFlow(false); await post("/api/claude/abo/abbrechen", {}).catch(() => {}); };
$("#clAboForget").onclick = async () => { if (!confirm("Claude-Abo von Akari trennen?")) return; await api("/api/claude/abo", { method: "DELETE" }); loadClaude(); };
$("#clApiSave").onclick = async () => {
  try { await post("/api/claude/api", { key: $("#clApiKey").value }); $("#clApiKey").value = ""; toast("API-Key gespeichert"); loadClaude(); }
  catch (e) { $("#clMsg").textContent = e.message; }
};
$("#clApiForget").onclick = async () => { if (!confirm("API-Key entfernen?")) return; await api("/api/claude/api", { method: "DELETE" }); loadClaude(); };

// ------------------------------------------------ Einstellungen & Aufträge
async function loadSettings() {
  if (!ME.admin) return;
  const s = await api("/api/settings");
  $("#backendWrap").hidden = false;
  const b = $("#backend"); b.value = s.backend; b.disabled = s.locked;
  b.querySelector('[value="abo"]').textContent = "Claude-Abo (Claude Code)" + (!s.abo ? " – nicht installiert" : s.abo_login ? "" : " – nicht angemeldet");
  b.querySelector('[value="api"]').textContent = "Claude API (extra Kosten)" + (s.api ? "" : " – nicht angemeldet");
}
$("#backend").onchange = async e => { try { await post("/api/settings", { backend: e.target.value }); } catch (err) { toast(err.message); } loadSettings(); };
function openJobs() { $("#jobs").classList.add("show"); }
$("#jobsBtn").onclick = () => $("#jobs").classList.toggle("show");
$("#jobsClose").onclick = () => $("#jobs").classList.remove("show");
let lastActive = 0;
const JOBART = { zusammenfassung: "✦ Zusammenfassung: ", praesentation: "◧ Präsentation: ", vortrag: "🎤 Vortrag: ", einordnen: "⇄ Neu einordnen: " };
async function loadJobs() {
  const jobs = await api("/api/jobs");
  const running = jobs.filter(j => j.status === "wartet" || j.status === "läuft"), active = running.length;
  const zf = new Set(running.filter(j => j.kind === "zusammenfassung").map(j => j.rel));
  if ([...zf].join("|") !== [...zfBusy].join("|")) { zfBusy = zf; if (data) renderList(); }
  $("#jobCount").textContent = active ? `(${active} aktiv)` : "";
  $("#jobList").replaceChildren(...(jobs.length ? jobs.map(j => {
    const cls = { "läuft": "in_arbeit", wartet: "warteschlange", fehler: "fehler" }[j.status] || "ausgefuellt";
    return el("div", { class: "job" }, el("div", { class: "top" }, el("span", { class: "rel" }, (JOBART[j.kind] || "") + j.rel.split("/").map(display).join(" › ")), el("span", { class: "chip s-" + cls }, j.status)),
      j.log.length ? el("pre", {}, j.log.join("\n")) : null);
  }) : [el("div", { class: "empty" }, "Noch keine Aufträge.")]));
  if (active !== lastActive) { lastActive = active; loadTree(); }
}
async function refresh() { await loadTree(); await loadJobs(); }
(async () => {
  ME = await api("/api/me");
  $("#userName").textContent = ME.anzeigename;
  $("#mUsers").hidden = !ME.admin;
  $("#mClaude").hidden = !ME.admin;
  $("#watchInfo").textContent = ME.watch ? "· Ordner „Eingang“ wird überwacht" : "";
  await refresh(); loadSettings();
  initPages();
  items = await api("/api/neu"); updateAddBadge();
  for (const it of items) if (it.vorschlag) edits[it.id] = { ...it.vorschlag, ziel: it.ziel };
})();
setInterval(() => loadJobs().catch(() => {}), 2500);
setInterval(() => { if (!document.querySelector(".modal.show")) loadTree().catch(() => {}); }, 15000);
