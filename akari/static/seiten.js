// Seiten neben der Ablage: Start (Dashboard), Aufgaben, Noten – dazu Fächer verwalten, Präsentationen und Präsentieren.
// Nutzt die Helfer aus app.js ($, el, api, post, toast, data, sel, loadTree, openFile …).

// ------------------------------------------------ Navigation zwischen den Seiten
const PAGES = ["start", "ablage", "aufgaben", "noten"];
let page = null, aufgabenCache = [], notenCache = null;
function showPage(name) {
  if (!PAGES.includes(name)) name = "start";
  page = name;
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.page === name));
  $("#main").hidden = name !== "ablage";
  $("#page").hidden = name === "ablage";
  if (location.hash.slice(1) !== name) history.replaceState(null, "", "#" + name);
  renderPage();
}
function renderPage() {
  if (page === "start") return renderStart();
  if (page === "aufgaben") return renderAufgaben();
  if (page === "noten") return renderNoten();
}
function initPages() {
  document.querySelectorAll("#tabs button").forEach(b => b.onclick = () => showPage(b.dataset.page));
  window.addEventListener("hashchange", () => showPage(location.hash.slice(1)));
  showPage(location.hash.slice(1) || "start");
  refreshTasks();
}
function goToFile(rel) {
  const fach = rel.split("/")[0];
  showPage("ablage");
  if (findFach(fach)) { sel = fach; localStorage.setItem("ak_sel", sel); renderNav(); renderList(); }
  const d = data && data.faecher.flatMap(f => f.themen.flatMap(t => t.dateien)).find(x => x.rel === rel || x.filled === rel);
  if (d) openFile(d);
}
function goToFach(name) { showPage("ablage"); if (findFach(name)) { sel = name; localStorage.setItem("ak_sel", sel); renderNav(); renderList(); } }

// ------------------------------------------------ Datum & Noten anzeigen
const pad = n => String(n).padStart(2, "0");
const isoOf = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const today = () => isoOf(new Date());
const addDays = (iso, n) => { const d = new Date(iso + "T12:00"); d.setDate(d.getDate() + n); return isoOf(d); };
const daysBetween = (a, b) => Math.round((new Date(b + "T12:00") - new Date(a + "T12:00")) / 864e5);
const WT = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
function dueText(f) {
  if (!f) return "";
  const day = f.slice(0, 10), time = f.length > 10 ? " " + f.slice(11, 16) : "", n = daysBetween(today(), day);
  if (n < 0) return (n === -1 ? "seit gestern" : `seit ${-n} Tagen`) + time;
  if (n === 0) return "heute" + time;
  if (n === 1) return "morgen" + time;
  const d = new Date(day + "T12:00");
  return (n < 7 ? WT[d.getDay()] : `${WT[d.getDay()]}, ${pad(d.getDate())}.${pad(d.getMonth() + 1)}.`) + time;
}
function dueClass(f) { if (!f) return ""; const n = daysBetween(today(), f.slice(0, 10)); return n < 0 ? "late" : n === 0 ? "today" : n <= 2 ? "soon" : ""; }
const fmtNote = v => v == null ? "–" : v.toFixed(2).replace(".", ",").replace(/0$/, "").replace(/,$/, "");
const noteClass = v => v == null ? "" : v <= 2.5 ? "good" : v <= 3.5 ? "ok" : v <= 4.5 ? "warn" : "bad";
const fachInfo = name => (data && data.faecher.find(f => f.name === name)) || { name, titel: "", farbe: "" };
const fachChip = name => name ? el("span", { class: "fchip", style: fachInfo(name).farbe ? `--f:${fachInfo(name).farbe}` : null, title: fachInfo(name).titel || null }, fachName(name)) : null;
function greeting() { const h = new Date().getHours(); return h < 5 ? "Gute Nacht" : h < 11 ? "Guten Morgen" : h < 17 ? "Hallo" : "Guten Abend"; }

// ------------------------------------------------ Aufgaben (gemeinsam für Start und Aufgaben-Seite)
async function refreshTasks() {
  aufgabenCache = await api("/api/aufgaben").catch(() => aufgabenCache);
  const due = aufgabenCache.filter(a => !a.erledigt && a.faellig && a.faellig.slice(0, 10) <= today()).length;
  $("#tbAufgaben").textContent = due ? String(due) : "";
  return aufgabenCache;
}
async function toggleTask(a, done) {
  try { await api(`/api/aufgaben/${a.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ erledigt: done }) }); }
  catch (e) { toast(e.message); }
  await refreshTasks(); renderPage();
  if (done) toast(`Erledigt: ${a.titel}`, ["Rückgängig", () => toggleTask(a, false)]);
}
function taskRow(a, compact) {
  const cb = el("input", { type: "checkbox", class: "tcheck", title: a.erledigt ? "wieder öffnen" : "erledigt", onclick: e => e.stopPropagation(), onchange: e => toggleTask(a, e.target.checked) });
  cb.checked = a.erledigt;
  return el("div", { class: "task" + (a.erledigt ? " done" : ""), onclick: () => openTask(a) },
    cb, el("div", { class: "tmain" },
      el("div", { class: "ttitle" }, a.titel),
      !compact && a.notiz ? el("div", { class: "tnote" }, a.notiz) : null),
    a.datei ? el("button", { class: "btn xs ghost", title: "Datei öffnen: " + a.datei, onclick: e => { e.stopPropagation(); goToFile(a.datei); } }, "📎") : null,
    fachChip(a.fach),
    a.faellig && !a.erledigt ? el("span", { class: "due " + dueClass(a.faellig) }, dueText(a.faellig)) : null);
}
let taskEdit = null;
function fachOptions(selEl, value, leer) {
  const fs = data ? data.faecher : [];
  selEl.replaceChildren(...(leer ? [el("option", { value: "" }, leer)] : []),
    ...fs.map(f => el("option", { value: f.name }, fachName(f.name) + (f.titel ? ` – ${f.titel}` : ""))));
  selEl.value = value || (leer ? "" : fs[0] ? fs[0].name : "");
}
function openTask(a, preset = {}) {
  taskEdit = a ? { ...a } : { titel: "", faellig: null, fach: null, notiz: "", datei: null, ...preset };
  $("#tkHead").textContent = a ? "Aufgabe bearbeiten" : "Neue Aufgabe";
  $("#tkTitel").value = taskEdit.titel || "";
  $("#tkDatum").value = taskEdit.faellig ? taskEdit.faellig.slice(0, 10) : "";
  $("#tkZeit").value = taskEdit.faellig && taskEdit.faellig.length > 10 ? taskEdit.faellig.slice(11, 16) : "";
  fachOptions($("#tkFach"), taskEdit.fach, "– kein Fach –");
  $("#tkNotiz").value = taskEdit.notiz || "";
  renderTaskFile();
  $("#tkDel").hidden = !a; $("#tkMsg").textContent = "";
  $("#taskDlg").classList.add("show"); $("#tkTitel").focus();
}
function renderTaskFile() {
  const r = taskEdit.datei;
  $("#tkDatei").replaceChildren(r ? el("span", {}, "📎 " + r.split("/").map(display).slice(-1)[0], " ",
    el("button", { class: "btn xs ghost", title: "Verknüpfung lösen", onclick: () => { taskEdit.datei = null; renderTaskFile(); } }, "✕"))
    : el("span", { class: "muted" }, "–  (im Viewer „＋ Aufgabe“)"));
}
$("#tkSave").onclick = async () => {
  const d = $("#tkDatum").value, t = $("#tkZeit").value;
  const body = { titel: $("#tkTitel").value, faellig: d ? (t ? `${d}T${t}` : d) : null, fach: $("#tkFach").value || null,
    notiz: $("#tkNotiz").value, datei: taskEdit.datei || null };
  try {
    if (taskEdit.id) await api(`/api/aufgaben/${taskEdit.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    else await post("/api/aufgaben", body);
    $("#taskDlg").classList.remove("show"); await refreshTasks(); renderPage();
  } catch (e) { $("#tkMsg").textContent = e.message; }
};
$("#tkTitel").onkeydown = e => { if (e.key === "Enter") $("#tkSave").click(); };
$("#tkDel").onclick = async () => {
  if (!taskEdit.id || !confirm(`Aufgabe „${taskEdit.titel}“ löschen?`)) return;
  await api(`/api/aufgaben/${taskEdit.id}`, { method: "DELETE" }).catch(e => toast(e.message));
  $("#taskDlg").classList.remove("show"); await refreshTasks(); renderPage();
};

// ------------------------------------------------ Start
async function renderStart() {
  const box = $("#page");
  if (!box.querySelector(".start")) box.replaceChildren(el("div", { class: "pagewrap" }, el("div", { class: "empty" }, el("span", { class: "spin" }), " Lade …")));
  let s;
  try { [s] = await Promise.all([api("/api/start"), refreshTasks()]); } catch (e) { box.replaceChildren(el("div", { class: "empty" }, e.message)); return; }
  if (page !== "start") return;
  notenCache = s.noten;
  const d = new Date();
  const datum = d.toLocaleDateString("de-DE", { weekday: "long", day: "numeric", month: "long" });
  const stat = (n, label, cls, onclick) => el("button", { class: "stat " + (cls || ""), onclick }, el("b", {}, n), el("span", {}, label));
  const blaetter = Object.values(s.offene_blaetter).reduce((a, b) => a + b, 0);

  // Aufgaben
  const quick = el("input", { type: "text", placeholder: "Neue Aufgabe … (Enter)", onkeydown: async e => {
    if (e.key !== "Enter" || !e.target.value.trim()) return;
    try { await post("/api/aufgaben", { titel: e.target.value, faellig: qDate.value || null }); e.target.value = ""; await refreshTasks(); renderStart(); }
    catch (err) { toast(err.message); }
  } });
  const qDate = el("input", { type: "date", title: "fällig am (optional)" });
  const offen = aufgabenCache.filter(a => !a.erledigt);
  const tasks = el("section", { class: "pcard span2" },
    el("div", { class: "phead" }, el("h3", {}, "Anstehend"), el("span", { class: "spacer" }),
      el("button", { class: "btn xs", onclick: () => showPage("aufgaben") }, "Alle Aufgaben")),
    el("div", { class: "quick" }, quick, qDate, el("button", { class: "btn xs", title: "mit Details", onclick: () => openTask(null) }, "＋")),
    offen.length ? el("div", { class: "tasks" }, ...offen.slice(0, 8).map(a => taskRow(a, true)))
      : el("div", { class: "muted pempty" }, "Nichts offen – schön! ✨"),
    offen.length > 8 ? el("button", { class: "btn xs ghost more", onclick: () => showPage("aufgaben") }, `+ ${offen.length - 8} weitere`) : null);

  // Noten
  const n = s.noten, mit = Object.entries(n.schnitt).filter(([, v]) => v != null);
  const noten = el("section", { class: "pcard" },
    el("div", { class: "phead" }, el("h3", {}, "Noten"), el("span", { class: "spacer" }),
      el("button", { class: "btn xs", onclick: () => openNote(null) }, "＋ Note"), el("button", { class: "btn xs", onclick: () => showPage("noten") }, "Alle")),
    el("div", { class: "bignote " + noteClass(n.gesamt) }, el("b", {}, fmtNote(n.gesamt)), el("span", { class: "muted small" }, n.gesamt == null ? "noch keine Noten" : "Gesamtschnitt")),
    mit.length ? el("div", { class: "nbars" }, ...mit.sort((a, b) => a[1] - b[1]).map(([f, v]) => el("div", { class: "nbar", onclick: () => showPage("noten") },
      el("span", { class: "nl" }, fachName(f)), el("span", { class: "track" }, el("span", { class: "fill " + noteClass(v), style: `width:${Math.max(6, (6 - v) / 5 * 100)}%` })),
      el("b", { class: noteClass(v) }, fmtNote(v))))) : null);

  // Offene Arbeitsblätter
  const ab = el("section", { class: "pcard" },
    el("div", { class: "phead" }, el("h3", {}, "Offene Arbeitsblätter")),
    blaetter ? el("div", { class: "flist" }, ...Object.entries(s.offene_blaetter).map(([f, c]) =>
      el("button", { class: "frow", onclick: () => goToFach(f) }, fachDot(fachInfo(f)), el("span", {}, fachName(f)), el("span", { class: "spacer" }), el("span", { class: "badge" }, String(c)))))
      : el("div", { class: "muted pempty" }, "Alle Arbeitsblätter sind ausgefüllt."));

  // Zuletzt
  const zl = el("section", { class: "pcard" },
    el("div", { class: "phead" }, el("h3", {}, "Zuletzt hinzugefügt")),
    s.zuletzt.length ? el("div", { class: "flist" }, ...s.zuletzt.map(z => el("button", { class: "frow", title: z.rel, onclick: () => goToFile(z.rel) },
      el("span", {}, ICON[z.typ] || "📎"), el("span", { class: "zn" }, z.name), el("span", { class: "spacer" }), fachChip(z.fach))))
      : el("div", { class: "muted pempty" }, "Noch nichts."),
    el("button", { class: "btn xs", onclick: () => openInbox() }, "＋ Dateien hinzufügen"));

  // Fächer
  const fc = el("section", { class: "pcard" },
    el("div", { class: "phead" }, el("h3", {}, "Fächer"), el("span", { class: "spacer" }), el("button", { class: "btn xs", onclick: () => openFaecher() }, "Verwalten")),
    s.faecher.length ? el("div", { class: "fchips" }, ...s.faecher.map(f => el("button", { class: "fchip big", style: f.farbe ? `--f:${f.farbe}` : null, onclick: () => goToFach(f.name) },
      fachName(f.name), f.titel ? el("small", {}, f.titel) : null)))
      : el("div", { class: "muted pempty" }, "Noch keine Fächer – leg welche an."));

  box.replaceChildren(el("div", { class: "pagewrap start" },
    el("div", { class: "hero" }, el("div", {}, el("h1", {}, `${greeting()}, ${ME.anzeigename}`), el("div", { class: "muted" }, datum)),
      el("div", { class: "stats" },
        stat(String(s.aufgaben_offen), "Aufgaben offen", "", () => showPage("aufgaben")),
        s.ueberfaellig ? stat(String(s.ueberfaellig), "überfällig", "late", () => showPage("aufgaben")) : null,
        stat(fmtNote(s.noten.gesamt), "Notenschnitt", noteClass(s.noten.gesamt), () => showPage("noten")),
        stat(String(blaetter), "Blätter offen", "", () => showPage("ablage")),
        s.auftraege ? stat(String(s.auftraege), "Claude arbeitet", "busy", () => openJobs()) : null)),
    el("div", { class: "pgrid" }, tasks, noten, ab, zl, fc)));
}

// ------------------------------------------------ Aufgaben-Seite
let showDone = false, taskFach = "";
async function renderAufgaben() {
  await refreshTasks();
  if (page !== "aufgaben") return;
  const t = today(), list = aufgabenCache.filter(a => !taskFach || a.fach === taskFach);
  const groups = [["Überfällig", a => a.faellig && a.faellig.slice(0, 10) < t, "late"], ["Heute", a => a.faellig && a.faellig.slice(0, 10) === t, "today"],
    ["Morgen", a => a.faellig && a.faellig.slice(0, 10) === addDays(t, 1)], ["Diese Woche", a => a.faellig && a.faellig.slice(0, 10) <= addDays(t, 7)],
    ["Später", a => !!a.faellig], ["Ohne Datum", () => true]];
  const open = list.filter(a => !a.erledigt), done = list.filter(a => a.erledigt), used = new Set();
  const sections = [];
  for (const [label, test, cls] of groups) {
    const items = open.filter(a => !used.has(a.id) && test(a));
    items.forEach(a => used.add(a.id));
    if (items.length) sections.push(el("section", { class: "tgroup " + (cls || "") }, el("h3", {}, label, el("span", { class: "muted" }, ` ${items.length}`)), ...items.map(a => taskRow(a))));
  }
  const fachSel = el("select", { onchange: e => { taskFach = e.target.value; renderAufgaben(); } });
  fachOptions(fachSel, taskFach, "Alle Fächer");
  const doneBtn = el("label", { class: "small muted" }, el("input", { type: "checkbox", onchange: e => { showDone = e.target.checked; renderAufgaben(); } }), ` Erledigte zeigen (${done.length})`);
  doneBtn.querySelector("input").checked = showDone;
  $("#page").replaceChildren(el("div", { class: "pagewrap narrowpage" },
    el("div", { class: "phero" }, el("h1", {}, "Aufgaben"), el("span", { class: "spacer" }), fachSel, doneBtn,
      el("button", { class: "btn primary", onclick: () => openTask(null, { fach: taskFach || null }) }, "＋ Neue Aufgabe")),
    sections.length ? el("div", {}, ...sections) : el("div", { class: "empty" }, open.length ? "" : "Keine offenen Aufgaben. 🎉"),
    showDone && done.length ? el("section", { class: "tgroup done" }, el("h3", {}, "Erledigt"), ...done.map(a => taskRow(a))) : null));
}

// ------------------------------------------------ Noten-Seite
let noteEdit = null;
async function loadNoten() { notenCache = await api("/api/noten"); return notenCache; }
function openNote(n, preset = {}) {
  const arten = (notenCache && notenCache.arten) || [];
  noteEdit = n ? { ...n } : { fach: preset.fach || sel, art: arten[0] && arten[0].id, datum: today(), titel: "" };
  $("#ntHead").textContent = n ? "Note bearbeiten" : "Note eintragen";
  fachOptions($("#ntFach"), noteEdit.fach);
  $("#ntArt").replaceChildren(...arten.map(a => el("option", { value: a.id }, `${a.name} (×${String(a.gewicht).replace(".", ",")})`)));
  $("#ntArt").value = noteEdit.art || "";
  $("#ntNote").value = n ? n.anzeige || fmtNote(n.wert) : "";
  $("#ntDatum").value = noteEdit.datum || today();
  $("#ntTitel").value = noteEdit.titel || "";
  $("#ntDel").hidden = !n; $("#ntMsg").textContent = "";
  $("#noteDlg").classList.add("show"); $("#ntNote").focus();
}
$("#ntSave").onclick = async () => {
  const body = { fach: $("#ntFach").value, note: $("#ntNote").value, art: $("#ntArt").value, datum: $("#ntDatum").value, titel: $("#ntTitel").value };
  try {
    if (noteEdit.id) await api(`/api/noten/${noteEdit.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    else await post("/api/noten", body);
    $("#noteDlg").classList.remove("show"); await loadNoten(); renderPage();
  } catch (e) { $("#ntMsg").textContent = e.message; }
};
$("#ntNote").onkeydown = e => { if (e.key === "Enter") $("#ntSave").click(); };
$("#ntDel").onclick = async () => {
  if (!noteEdit.id || !confirm("Note löschen?")) return;
  await api(`/api/noten/${noteEdit.id}`, { method: "DELETE" }).catch(e => toast(e.message));
  $("#noteDlg").classList.remove("show"); await loadNoten(); renderPage();
};
// Wenn die Notenarten-Liste offen ist, wird sie nicht bei jedem Neuzeichnen zurückgesetzt
let artenOpen = false;
async function renderNoten() {
  if (!notenCache || !notenCache.arten) await loadNoten(); else loadNoten().then(() => page === "noten" && !artenOpen && drawNoten());
  if (page === "noten") drawNoten();
}
function drawNoten() {
  const n = notenCache, artName = id => (n.arten.find(a => a.id === id) || { name: id }).name;
  const faecher = [...new Set([...(data ? data.faecher.map(f => f.name) : []), ...n.noten.map(x => x.fach)])];
  const cards = faecher.map(f => {
    const ns = n.noten.filter(x => x.fach === f).sort((a, b) => a.datum.localeCompare(b.datum)), v = n.schnitt[f];
    return el("section", { class: "pcard ncard" },
      el("div", { class: "phead" }, fachDot(fachInfo(f)), el("h3", {}, fachName(f), fachInfo(f).titel ? el("small", { class: "muted" }, " " + fachInfo(f).titel) : null),
        el("span", { class: "spacer" }), el("span", { class: "nschnitt " + noteClass(v) }, fmtNote(v))),
      ns.length ? el("table", { class: "ntable" }, el("tbody", {}, ...ns.map(x => el("tr", { onclick: () => openNote(x) },
        el("td", { class: "nv " + noteClass(x.wert) }, x.anzeige || fmtNote(x.wert)), el("td", {}, x.titel || artName(x.art), x.titel ? el("div", { class: "muted small" }, artName(x.art)) : null),
        el("td", { class: "muted small nd" }, x.datum.split("-").reverse().join(".")))))) : el("div", { class: "muted pempty" }, "noch keine Noten"),
      el("button", { class: "btn xs ghost", onclick: () => openNote(null, { fach: f }) }, "＋ Note"));
  });
  const arten = el("details", { class: "pcard arten", open: artenOpen, ontoggle: e => { artenOpen = e.target.open; } },
    el("summary", {}, "Notenarten & Gewichtung"),
    el("div", { class: "muted small" }, "Schnitt je Fach = Summe (Gewicht × Note) ÷ Summe der Gewichte. Der Gesamtschnitt ist das Mittel der Fach-Schnitte."),
    el("div", { id: "artRows" }, ...n.arten.map(a => artRow(a))),
    el("div", { class: "btns" }, el("button", { class: "btn xs", onclick: () => $("#artRows").append(artRow({ id: "", name: "", gewicht: 1 })) }, "＋ Art"),
      el("span", { class: "spacer" }), el("span", { class: "muted small", id: "artMsg" }),
      el("button", { class: "btn xs primary", onclick: saveArten }, "Speichern")));
  $("#page").replaceChildren(el("div", { class: "pagewrap" },
    el("div", { class: "phero" }, el("h1", {}, "Noten"),
      el("span", { class: "bignote inline " + noteClass(n.gesamt) }, el("b", {}, fmtNote(n.gesamt)), el("span", { class: "muted small" }, "Gesamtschnitt")),
      el("span", { class: "spacer" }), el("button", { class: "btn primary", onclick: () => openNote(null) }, "＋ Note eintragen")),
    faecher.length ? el("div", { class: "pgrid" }, ...cards) : el("div", { class: "empty" }, "Leg zuerst Fächer an."),
    arten));
}
function artRow(a) {
  return el("div", { class: "artrow", "data-id": a.id },
    el("input", { type: "text", class: "an", value: a.name, placeholder: "Name, z. B. Schulaufgabe" }),
    el("label", { class: "small muted" }, "Gewicht ", el("input", { type: "number", class: "ag", value: String(a.gewicht), min: "0.1", max: "10", step: "0.5" })),
    el("button", { class: "btn xs ghost danger", title: "entfernen", onclick: e => e.target.closest(".artrow").remove() }, "✕"));
}
async function saveArten() {
  const arten = [...document.querySelectorAll("#artRows .artrow")].map(r => ({ id: r.dataset.id, name: r.querySelector(".an").value, gewicht: r.querySelector(".ag").value }));
  try { await api("/api/notenarten", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ arten }) }); await loadNoten(); toast("Notenarten gespeichert"); drawNoten(); }
  catch (e) { $("#artMsg").textContent = e.message; }
}

// ------------------------------------------------ Fächer verwalten
async function openFaecher() { $("#nfMsg").textContent = ""; $("#faecherDlg").classList.add("show"); await loadFaecher(); }
let fachListe = [];
async function loadFaecher() {
  fachListe = await api("/api/faecher");
  $("#fachRows").replaceChildren(...(fachListe.length ? fachListe.map((f, i) => fachRow(f, i)) : [el("div", { class: "muted small" }, "Noch keine Fächer.")]));
}
function fachRow(f, i) {
  const name = el("input", { type: "text", value: f.name, title: "Kurzname = Ordnername (Umbenennen verschiebt den Ordner)" });
  const titel = el("input", { type: "text", value: f.titel, placeholder: "voller Name" });
  const farbe = el("input", { type: "color", value: f.farbe || "#a1c9fd", title: "Farbe" });
  const save = async () => {
    try {
      const r = await api(`/api/faecher/${encodeURIComponent(f.name)}`, { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.value, titel: titel.value, farbe: farbe.value }) });
      if (sel === f.name) { sel = r.name; localStorage.setItem("ak_sel", sel); }
      toast("Gespeichert"); await loadFaecher(); await loadTree(); renderPage();
    } catch (e) { $("#nfMsg").textContent = e.message; }
  };
  const move = async d => {
    const names = fachListe.map(x => x.name), j = i + d;
    if (j < 0 || j >= names.length) return;
    [names[i], names[j]] = [names[j], names[i]];
    await post("/api/faecher-reihenfolge", { namen: names }); await loadFaecher(); await loadTree(); renderPage();
  };
  const einordnen = async entfernen => {
    const msg = entfernen
      ? `Fach „${fachName(f.name)}“ auflösen?\n\nClaude verteilt die ${f.dateien} Datei(en) auf die anderen Fächer (mit Originalen). Danach wird das Fach entfernt.`
      : `Claude prüft alle ${f.dateien} Datei(en) in „${fachName(f.name)}“ und verschiebt die, die eindeutig in ein anderes Fach gehören.\n\nEin Claude-Aufruf pro Thema.`;
    if (!confirm(msg)) return;
    try { await post(`/api/faecher/${encodeURIComponent(f.name)}/einordnen`, { entfernen }); $("#faecherDlg").classList.remove("show"); openJobs(); loadJobs(); }
    catch (e) { $("#nfMsg").textContent = e.message; }
  };
  const remove = async () => {
    if (f.dateien) return einordnen(true);
    if (!confirm(`Leeres Fach „${fachName(f.name)}“ entfernen?`)) return;
    try { await api(`/api/faecher/${encodeURIComponent(f.name)}`, { method: "DELETE" }); await loadFaecher(); await loadTree(); renderPage(); }
    catch (e) { $("#nfMsg").textContent = e.message; }
  };
  return el("div", { class: "fachrow" },
    el("span", { class: "ord" }, el("button", { class: "btn xs ghost", title: "nach oben", disabled: i === 0, onclick: () => move(-1) }, "↑"),
      el("button", { class: "btn xs ghost", title: "nach unten", disabled: i === fachListe.length - 1, onclick: () => move(1) }, "↓")),
    farbe, name, titel, el("span", { class: "muted small cnt" }, `${f.dateien} Dateien`),
    el("button", { class: "btn xs primary", onclick: save }, "Speichern"),
    f.dateien ? el("button", { class: "btn xs", title: "Claude prüft, ob Dateien in ein anderes Fach gehören", onclick: () => einordnen(false) }, "⇄ Neu einordnen") : null,
    el("button", { class: "btn xs danger", title: f.dateien ? "Fach auflösen: Dateien wandern in andere Fächer" : "leeres Fach entfernen", onclick: remove }, f.dateien ? "Auflösen" : "Entfernen"));
}
$("#nfAdd").onclick = async () => {
  try {
    await post("/api/faecher", { name: $("#nfName").value, titel: $("#nfTitel").value, farbe: $("#nfFarbe").value });
    $("#nfName").value = $("#nfTitel").value = ""; $("#nfMsg").textContent = "";
    await loadFaecher(); await loadTree(); renderPage();
  } catch (e) { $("#nfMsg").textContent = e.message; }
};
$("#mFaecher").onclick = () => openFaecher();

// ------------------------------------------------ Präsentation erstellen
let praesiTopic = null;
function openPraesi(t, f) {
  praesiTopic = t;
  $("#prWo").textContent = `${fachName(f.name)} › ${t.titel}`;
  $("#prThema").value = t.titel; $("#prHinweise").value = "";
  $("#praesiDlg").classList.add("show"); $("#prThema").focus();
}
$("#prGo").onclick = async () => {
  try {
    await post("/api/praesentation", { rel: praesiTopic.rel, thema: $("#prThema").value, folien: +$("#prFolien").value || 8,
      dauer: +$("#prDauer").value || 10, hinweise: $("#prHinweise").value });
    $("#praesiDlg").classList.remove("show"); toast("Claude erstellt die Präsentation – Fortschritt unter „Aufträge“"); openJobs(); loadJobs();
  } catch (e) { toast(e.message); }
};

// ------------------------------------------------ Präsentieren (Vollbild, Folie für Folie)
let ps = null;
function psSrc(i) { return `/render?rel=${encodeURIComponent(ps.rel)}&p=${i}&w=${Math.min(2400, Math.round(screen.width * devicePixelRatio))}`; }
function psShow(i) {
  ps.i = Math.max(0, Math.min(ps.n - 1, i));
  $("#psImg").src = psSrc(ps.i);
  $("#psNum").textContent = `${ps.i + 1} / ${ps.n}`;
  if (ps.i + 1 < ps.n) new Image().src = psSrc(ps.i + 1);   // nächste Folie vorladen
}
function present(rel, pages, name) {
  ps = { rel, n: pages.length, i: 0, name };
  const box = $("#present"); box.classList.add("show"); box.focus();
  if (box.requestFullscreen) box.requestFullscreen().catch(() => {});
  psShow(0);
}
function psClose() {
  if (!ps) return;
  ps = null; $("#present").classList.remove("show"); $("#psImg").removeAttribute("src");
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && ps) psClose(); });
document.addEventListener("keydown", e => {
  if (!ps) return;
  const k = e.key;
  if (["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"].includes(k)) psShow(ps.i + 1);
  else if (["ArrowLeft", "ArrowUp", "PageUp", "Backspace"].includes(k)) psShow(ps.i - 1);
  else if (k === "Home") psShow(0);
  else if (k === "End") psShow(ps.n - 1);
  else if (k === "Escape") psClose();
  else return;
  e.preventDefault(); e.stopPropagation();
}, true);
$("#psImg").onclick = e => { const r = e.target.getBoundingClientRect(); psShow(ps.i + (e.clientX - r.left < r.width / 3 ? -1 : 1)); };
$("#psPrev").onclick = () => psShow(ps.i - 1);
$("#psNext").onclick = () => psShow(ps.i + 1);
$("#psClose").onclick = psClose;
