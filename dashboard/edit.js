/* The shared LaTeX editor page: files, text, PDF, agent, references and versions. Uses the helpers in app.js. */
let openPaper = null;  // the live connection of the paper on screen
const closePaper = () => { openPaper?.close(); openPaper = null; document.body.classList.remove("wide"); };
/* This browser's personal key. It shows the server who you are in a shared paper; there are no accounts. */
const myKey = () => {
  let k = localStorage.getItem("myKey") || "";
  if (!/^[0-9a-f]{64}$/.test(k)) localStorage.setItem("myKey", k = [...crypto.getRandomValues(new Uint8Array(32))].map(b => b.toString(16).padStart(2, "0")).join(""));
  return k;
};
let ticket = "";  // lets pictures and downloads of the open paper through, because they cannot send the key
const paperUrl = id => `${API}/api/projects/${encodeURIComponent(id)}`;
const paperFile = (id, f) => `${paperUrl(id)}/files/${f.split("/").map(encodeURIComponent).join("/")}?k=${ticket}`;
const ago = t => { const s = Date.now() / 1000 - t; return s < 60 ? "just now" : s < 3600 ? `${plural(Math.round(s / 60), "minute")} ago` : s < 86400 ? `${plural(Math.round(s / 3600), "hour")} ago` : new Date(t * 1000).toLocaleDateString("en", { day: "numeric", month: "short" }); };
const PEOPLE = ["#166534", "#1d4b91", "#9a3412", "#7e22ce", "#0f766e", "#be123c", "#854d0e", "#4338ca"];
const me = () => {
  let color = localStorage.getItem("myColor");
  if (!color) localStorage.setItem("myColor", color = PEOPLE[Math.floor(Math.random() * PEOPLE.length)]);
  return { name: localStorage.getItem("myName") || "", color };
};

/* one small question in a dialog; gives back the answer, or null when closed */
function askFor({ title, text, label, value = "", type = "text", ok = "Save" }) {
  return new Promise(done => {
    const d = document.createElement("dialog");
    d.className = "ask-box"; d.setAttribute("aria-label", title);
    d.innerHTML = `<form method="dialog"><h2>${esc(title)}</h2>${text ? `<p class="soft">${esc(text)}</p>` : ""}${label ? `<label>${esc(label)}<input name="v" type="${type}" maxlength="200" value="${esc(value)}" autocomplete="off"></label>` : ""}<div class="row"><button class="primary" value="ok">${esc(ok)}</button><button value="" formnovalidate>Cancel</button></div></form>`;
    document.body.append(d);
    d.onclose = () => { const v = d.returnValue === "ok" ? (label ? $("input", d).value.trim() : true) : null; d.remove(); done(v || (label ? null : false)); };
    d.showModal(); $("input", d)?.select();
  });
}
function toast(text, bad = false) {
  $("#toast")?.remove();
  const t = document.createElement("div");
  t.id = "toast"; t.className = bad ? "bad" : ""; t.setAttribute("role", bad ? "alert" : "status"); t.textContent = text;
  document.body.append(t); t.popover = "manual"; t.showPopover?.();  // above an open window
  setTimeout(() => t.remove(), bad ? 9000 : 4500);
}
/* changes to a paper; asks for the editing code when this server wants one */
async function change(path, body, method = "POST", raw = false) {
  for (let i = 0; ; i++) {
    try {
      return await api(path, { method, body: raw ? body : JSON.stringify(body ?? {}), headers: { "Content-Type": raw ? "application/octet-stream" : "application/json", "X-Edit-Code": localStorage.getItem("editCode") || "" } });
    } catch (e) {
      if (!/editing code/.test(e.message) || i > 2) throw e;
      if (!await askCode()) throw e;
    }
  }
}
async function askCode() {
  const c = await askFor({ title: "Editing code", text: "The owner of this server gave it a code. It is needed to put a paper into the editor and to write one with the server's API keys. Invited people do not need it.", label: "Code", type: "password", ok: "Continue" });
  if (c) localStorage.setItem("editCode", c);
  return c;
}
async function editRun(run) { const p = await change("/api/projects", { run, ...me() }); location.hash = "#/edit/" + p.id; }
const formatOptions = (list, chosen) => list.map(f => `<option value="${f.id}"${f.id === chosen ? " selected" : ""}>${esc(f.name)}</option>`).join("");
const formatNote = f => f ? `${f.about}. ${f.rule ? f.rule[0].toUpperCase() + f.rule.slice(1) + "." : ""} ${f.note || ""}` : "";

/* ------------------------------------------------------------------ list of papers */
async function viewEditList(_a, _s, current) {
  loading("Loading papers…");
  const [list, formats, runs] = await Promise.all([api("/api/projects"), api("/api/formats"), api("/api/runs")]);
  if (!current()) return;
  const free = runs.filter(r => r.pdf && !isLive(r) && !list.some(p => p.run === r.id));
  const name = id => formats.find(f => f.id === id)?.name || "Own style";
  view().innerHTML = `${head("LaTeX editor", "Edit a paper together in the browser. Invite as many people as you like, decide who may edit, and let the agent check the text.")}
  <div class="grid g21"><div class="grid">
    ${card("Papers in the editor", "", list.length ? `<div class="flush scroll"><table class="stack"><thead><tr><th>Paper</th><th>Format</th><th>You</th><th>Here now</th><th>Last change</th></tr></thead><tbody>${list.map(p => `<tr class="click" data-href="#/edit/${p.id}"><td><a class="t-title" href="#/edit/${p.id}">${esc(p.title)}</a></td><td>${esc(name(p.format))}</td><td>${p.owner ? "Owner" : p.edit ? "Can edit" : "Can read"}</td><td>${p.editors ? plural(p.editors, "person").replace("persons", "people") : "–"}</td><td style="white-space:nowrap">${ago(p.changed)}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">${tile("code")}<h2>No paper here yet</h2><p>Start an empty one, open a zip, or take a paper the agents wrote.</p></div>`)}
    ${free.length ? card("Written by the agents", "Open one to change it. The original stays as it is.", `<div class="pick-list">${free.map(r => `<div><span>${esc(r.title)}<small class="soft">${esc(r.sample ? r.sample_label : day(r.created))}</small></span><button data-run="${esc(r.id)}" type="button">Edit</button></div>`).join("")}</div>`) : ""}
  </div><div class="grid rail">
    ${card("Start an empty paper", "", `<form id="start"><label for="t">Title</label><input id="t" maxlength="300" placeholder="Working title"><label for="f" style="margin-top:14px">Format</label><select id="f">${formatOptions(formats, "ieee")}</select><p class="small soft" id="fn" style="margin-top:8px"></p><button class="primary" style="width:100%;margin-top:14px">Create</button></form>`)}
    ${card("Open a zip", "", `<p class="soft">For example one from Overleaf: Menu, then Download, then Source.</p><button id="zip" type="button" style="width:100%;margin-top:14px">${icon("upload")}Choose a zip file</button><input type="file" id="zipf" accept=".zip" hidden>`)}
  </div></div>`;
  rowLinks(); labelCells(view());
  const note = () => { $("#fn").textContent = formatNote(formats.find(f => f.id === $("#f").value)); };
  note(); $("#f").onchange = note;
  const go = async (btn, fn) => { btn.disabled = true; try { const p = await fn(); if (p) location.hash = "#/edit/" + p.id; } catch (e) { toast(e.message, true); } btn.disabled = false; };
  $("#start").onsubmit = e => { e.preventDefault(); go($("#start button"), () => change("/api/projects", { title: $("#t").value.trim() || "Untitled paper", format: $("#f").value, ...me() })); };
  $$("[data-run]").forEach(b => b.onclick = () => go(b, () => change("/api/projects", { run: b.dataset.run, ...me() })));
  $("#zip").onclick = () => $("#zipf").click();
  $("#zipf").onchange = e => { const f = e.target.files[0]; if (f) go($("#zip"), () => change("/api/projects/import", f, "POST", true)); e.target.value = ""; };
}

/* ------------------------------------------------------------------ the editor */
const loadScript = src => new Promise((ok, no) => { if (window.PaperEditor) return ok(); const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = () => no(new Error("The editor could not be loaded")); document.head.append(s); });

function noEntry(title, text, button) {
  closePaper(); crumbs(["LaTeX editor", "#/edit"], [title]);
  view().innerHTML = `<div class="empty">${tile("users")}<h2>${esc(title)}</h2><p>${esc(text)}</p>${button ? `<button type="button" id="takeOver">${esc(button)}</button>` : `<a class="btn" href="#/edit">Your papers</a>`}</div>`;
}
/* the third part of the address is the invite link: #/edit/<paper>/<invite> */
async function viewEdit(pid, invite, current) {
  if (!pid) return viewEditList(null, null, current);
  loading("Opening the paper…");
  const base = "/api/projects/" + encodeURIComponent(pid);
  if (!me().name) {
    const n = await askFor({ title: "Your name", text: "Other people in the paper see it.", label: "Name", ok: "Open the paper" });
    if (!current()) return;
    localStorage.setItem("myName", n || "Guest");
  }
  const enter = more => change(base + "/enter", { link: invite || "", ...me(), ...more });
  const got = await enter();
  if (!current()) return;
  if (!got.me) {
    noEntry("You need an invite", "Ask the owner of this paper for the invite link. If you had one, the owner may have made a new link since then.", got.can_take_over && "This is my computer: make me the owner");
    if ($("#takeOver")) $("#takeOver").onclick = async () => { if (await askFor({ title: "Become the owner?", text: "You sit at the computer this server runs on, so you can take over the paper, for example after you changed your browser. The owner before you can still edit and share.", ok: "Become the owner" })) { await enter({ take_over: true }); route(); } };
    return;
  }
  if (invite) history.replaceState(null, "", "#/edit/" + encodeURIComponent(pid));  // so nobody copies the invite out of the address bar by accident
  const [p, formats] = await Promise.all([api(base), api("/api/formats"), loadScript("static/editor.js?v=23")]);
  if (!current()) return;
  ticket = p.ticket;
  let mine = p.me, members = [], link = null;
  document.body.classList.add("wide");
  crumbs(["LaTeX editor", "#/edit"], [p.title]);
  let files = p.files, file = "main.tex", build = p.build, pages = p.pages, sugg = p.suggestions, chat = p.agent_chat, zoom = 100, building = p.busy === "build", asking = p.busy === "agent", ready = false, picked = "", stamp = Date.now(), format = p.format;
  const open = () => sugg.filter(s => s.status === "open");
  const wait = "aria-busy=true";
  view().innerHTML = `<div class="bench" id="bench" data-pane="text">
    <div class="bench-bar"><span id="state" class="soft small" role="status">Connecting…</span><span id="people" class="people"></span><span id="reads" class="reads" hidden>You can read this paper<button type="button" id="askEdit">Ask to edit</button></span><span class="grow"></span>
      <select id="fmt" aria-label="Paper format">${format && formats.some(f => f.id === format) ? "" : `<option value="">Own style</option>`}${formatOptions(formats, format)}</select>
      <button id="share" type="button">${icon("users")}Share<b id="asksN" class="dot" hidden></b></button><a class="btn" href="${paperUrl(pid)}/overleaf.zip?k=${ticket}" title="A zip that Overleaf opens directly">${icon("down")}Overleaf zip</a><button class="primary" id="build" type="button">Build PDF</button></div>
    <div class="bench-tabs" role="tablist" id="btabs">${[["files", "Files"], ["text", "Text"], ["pdf", "PDF"], ["agent", "Agent"], ["refs", "References"], ["versions", "Versions"]].map(([k, t]) => `<button type="button" role="tab" data-p="${k}">${t}${k === "agent" ? ' <b id="openN" hidden></b>' : ""}</button>`).join("")}</div>
    <section class="b-files" aria-label="Files"><div id="files"></div><div class="row"><button id="newFile" type="button">New file</button><button id="up" type="button">Upload</button></div><input type="file" id="upf" multiple hidden accept=".tex,.bib,.sty,.cls,.bst,.txt,.md,.drawio,.png,.jpg,.jpeg,.pdf"></section>
    <section class="b-text" aria-label="Text"><div class="b-head"><b id="fname"></b><span class="grow"></span><button class="quiet" id="toPdf" type="button" title="Show the place of the cursor in the PDF">Show in PDF</button><button class="quiet" id="undo" type="button">Undo</button><button class="quiet" id="redo" type="button">Redo</button><button class="quiet" id="find" type="button">Find</button></div><div id="cm"></div></section>
    <div class="split" id="split" role="separator" aria-orientation="vertical" aria-label="Width of the text" tabindex="0"></div>
    <section class="b-side" aria-label="Paper"><div id="p-pdf"></div><div id="p-agent"></div><div id="p-refs"></div><div id="p-versions"></div></section></div>`;
  const bench = $("#bench");
  let side = "pdf", people = [];

  const show = pane => {
    bench.dataset.pane = pane;
    if (!["files", "text"].includes(pane)) side = pane;
    for (const k of ["pdf", "agent", "refs", "versions"]) $("#p-" + k).hidden = k !== side;
    $$("#btabs button").forEach(b => b.setAttribute("aria-selected", b.dataset.p === pane || (b.dataset.p === side && matchMedia("(min-width: 901px)").matches)));
    if (pane === "versions") drawVersions();
  };
  $("#btabs").onclick = e => { const b = e.target.closest("button"); if (b) show(b.dataset.p); };
  const small = () => matchMedia("(max-width: 900px)").matches;
  const state = (t, bad) => { $("#state").textContent = t; $("#state").classList.toggle("warn", !!bad); };

  /* ---- files */
  function drawFiles() {
    const main = files.filter(f => f.editable && f.name !== "README.txt"), pics = files.filter(f => f.picture || f.name.endsWith(".drawio")), rest = files.filter(f => !main.includes(f) && !pics.includes(f));
    const row = f => `<li><button type="button" data-f="${esc(f.name)}" ${f.name === file ? 'aria-current="true"' : ""}>${esc(f.name.replace(/^figures\//, ""))}</button>${f.name === "main.tex" ? "" : `<button type="button" class="x" data-x="${esc(f.name)}" aria-label="Delete ${esc(f.name)}">×</button>`}</li>`;
    $("#files").innerHTML = `<ul>${main.map(row).join("")}</ul>${pics.length ? `<h3>Figures</h3><ul>${pics.map(row).join("")}</ul>` : ""}${rest.length ? `<details><summary>Style files</summary><ul>${rest.map(row).join("")}</ul></details>` : ""}`;
  }
  $("#files").onclick = async e => {
    const f = e.target.dataset.f, x = e.target.dataset.x;
    if (f) openFile(f);
    if (x && await askFor({ title: `Delete ${x}?`, text: /\.(tex|bib|txt|md)$/.test(x) ? "The text stays in Versions, so it can be brought back." : "This file cannot be brought back.", ok: "Delete" }))
      try { await change(`${base}/files/${x.split("/").map(encodeURIComponent).join("/")}`, null, "DELETE"); if (file === x) openFile("main.tex"); } catch (er) { toast(er.message, true); }
  };
  const put = (n, data) => change(`${base}/files/${n.split("/").map(encodeURIComponent).join("/")}`, data, "PUT", true);
  $("#newFile").onclick = async () => {
    let n = await askFor({ title: "New file", text: "For example appendix.tex. Put it in the paper with \\input{appendix}.", label: "File name", ok: "Create" });
    if (!n) return;
    if (!/\.\w+$/.test(n)) n += ".tex";
    if (files.some(f => f.name === n)) return openFile(n);
    try { files = (await put(n, "")).files; openFile(n); } catch (e) { toast(e.message, true); }
  };
  $("#up").onclick = () => $("#upf").click();
  $("#upf").onchange = async e => {
    const list = [...e.target.files]; e.target.value = "";
    for (const f of list) try {
      const n = (/\.(png|jpe?g|pdf|drawio)$/i.test(f.name) ? "figures/" : "") + f.name.replace(/[^\w.\- ]/g, "_");
      const r = await put(n, f); files = r.files; toast(r.note || `${f.name} is uploaded`);
    } catch (er) { toast(`${f.name}: ${er.message}`, true); }
    drawFiles();
  };
  function openFile(f, line, spot) {
    file = f; $("#fname").textContent = f; drawFiles();
    const info = files.find(x => x.name === f), box = $("#cm");
    box.innerHTML = "";
    if (info && !info.editable) {
      const url = paperFile(pid, f);
      box.innerHTML = `<div class="b-pic">${/\.(png|jpe?g)$/i.test(f) ? `<img src="${url}&t=${Date.now()}" alt="${esc(f)}">` : /\.drawio$/i.test(f) ? "<p>This is a draw.io drawing. Download it, change it in the free draw.io app, and upload it again. The picture in the paper is then made new.</p>" : "<p>This file belongs to the style of the conference and is not edited here.</p>"}<p><a class="btn" href="${url}" download>${icon("down")}Download</a></p></div>`;
    } else {
      openPaper.show(box, f, { readOnly: !mine.edit, onSave: doBuild, onPoint: at => { if (side === "pdf" && !small()) showInPdf(at); }, onSelect: s => { picked = s.text; const el = $("#picked"); if (el) { el.hidden = !picked; el.textContent = `Only the selected text (${plural(picked.split(/\s+/).filter(Boolean).length, "word")})`; } } });
      markAll(); if (spot) openPaper.spot(spot.line, spot.column, spot.length); else if (line) openPaper.goto(line);
    }
    if (small()) show("text");
  }
  const goto = (f, line) => { if (file !== f) openFile(f, line); else openPaper.goto(line); if (small()) show("text"); };
  const showSpot = s => { if (small()) show("text"); if (file !== s.file) openFile(s.file, 0, s); else openPaper.spot(s.line, s.column, s.length); };
  /* a yellow mark over a word in the PDF */
  function markPdf(page, boxes, move) {
    $$(".pdf-spot").forEach(x => x.remove());
    const holder = $(`.b-page[data-page="${page}"]`);
    if (!holder) return;
    const made = boxes.map(([x0, y0, x1, y1]) => { const d = document.createElement("span"); d.className = "pdf-spot"; d.style.cssText = `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%`; holder.append(d); return d; });
    if (move) {
      const box = $("#p-pdf"), a = made[0].getBoundingClientRect(), b = box.getBoundingClientRect();
      if (a.top < b.top + 50 || a.bottom > b.bottom - 30) box.scrollTo({ top: box.scrollTop + a.top - b.top - b.height / 3, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
      if (a.left < b.left || a.right > b.right) made[0].scrollIntoView({ block: "nearest", inline: "center" });
    }
    setTimeout(() => made.forEach(d => d.remove()), 4000);
  }
  let pointed = 0;
  async function showInPdf(at, asked) {
    if (!pages) { if (asked) toast("There is no PDF yet. Press Build PDF first."); return; }
    const mine = ++pointed, r = await change(base + "/show", at).catch(() => ({}));
    if (mine !== pointed || !current()) return;
    if (asked) show("pdf");
    if (r.page) markPdf(r.page, r.boxes, true); else if (asked) toast("This place is not in the PDF. Build it again if the text is new.");
  }
  $("#toPdf").onclick = () => { if (editing()) showInPdf(openPaper.place(), true); };
  const editing = () => files.find(x => x.name === file)?.editable;
  const markAll = () => { if (!editing() || !ready) return; openPaper.mark(open().filter(s => s.file === file).map(s => s.find)); openPaper.problems([...(build?.errors || []).filter(e => e.file === file), ...(file === "main.tex" ? (build?.warnings || []).map(w => ({ ...w, warning: true })) : [])]); };
  $("#undo").onclick = () => openPaper.undo(); $("#redo").onclick = () => openPaper.redo(); $("#find").onclick = () => editing() && openPaper.search();

  /* ---- PDF */
  function drawPdf() {
    const b = build, errs = b && !b.ok ? b.errors : [], warn = b?.ok ? b.warnings || [] : [];
    const over = b?.ok && b.limit && b.main_pages > b.limit + 0.02;
    const item = x => `<li>${x.line ? `<button class="link" type="button" data-file="${esc(x.file || "main.tex")}" data-line="${x.line}">Line ${x.line}</button> ` : ""}${esc(x.message)}</li>`;
    const top = $("#p-pdf").scrollTop;
    $("#p-pdf").innerHTML = `${building ? `<p class="b-note" ${wait}>Building the PDF…</p>` : ""}
      ${errs.length ? `<div class="b-note bad"><b>The PDF could not be built${pages ? ". You see the last good one." : "."}</b><ul>${errs.map(item).join("")}</ul><button type="button" id="fix">Let the agent repair it</button></div>` : ""}
      ${over ? `<p class="b-note amber">The main text has ${fmt(b.main_pages, 1)} pages. The limit is ${b.limit} (${esc(b.rule)}).</p>` : ""}
      ${warn.length ? `<details class="b-note"><summary>${plural(warn.length, "warning")}</summary><ul>${warn.map(item).join("")}</ul></details>` : ""}
      ${pages ? `<div class="b-tools"><span class="soft small">${plural(pages, "page")}. Click a word to find it in the text, and the other way round.</span><span class="grow"></span><button class="quiet" type="button" data-z="-25" aria-label="Smaller">−</button><button class="quiet" type="button" data-z="25" aria-label="Bigger">+</button><a class="btn quiet" href="${paperUrl(pid)}/paper.pdf?k=${ticket}" target="_blank" rel="noopener">Open PDF</a></div><div class="b-pages">${Array.from({ length: pages }, (_, i) => `<div class="b-page" data-page="${i + 1}" style="width:${zoom}%"><img data-n="${i + 1}" src="${paperUrl(pid)}/pages/${i + 1}.png?k=${ticket}&t=${stamp}" alt="Page ${i + 1} of ${pages}" ${i > 2 ? 'loading="lazy"' : ""}></div>`).join("")}</div>` : building || errs.length ? "" : `<div class="empty">${tile("file")}<h2>No PDF yet</h2><p>${mine.edit ? "Press Build PDF, or Ctrl+S in the text." : "Somebody who can edit has to build it first."}</p></div>`}`;
    $$(".b-pages img").forEach(i => { i.onload = () => $(".b-pages")?.style.setProperty("--ratio", i.naturalWidth / i.naturalHeight); });
    $("#p-pdf").scrollTop = top;
  }
  $("#p-pdf").onclick = async e => {
    const t = e.target.closest("button, img");
    if (!t) return;
    if (t.dataset.z) { zoom = Math.min(250, Math.max(50, zoom + +t.dataset.z)); $$(".b-page").forEach(i => { i.style.width = zoom + "%"; }); }
    else if (t.dataset.line) goto(t.dataset.file, +t.dataset.line);
    else if (t.id === "fix") { show("agent"); ask("fix"); }
    else if (t.dataset.n) {
      const r = t.getBoundingClientRect();
      const l = await change(base + "/locate", { page: +t.dataset.n, x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) }).catch(() => ({}));
      if (l.line) showSpot(l); else toast("This place was not found in the text");
    }
  };
  const drawBuild = () => { $("#build").disabled = building; $("#build").textContent = building ? "Building…" : "Build PDF"; drawPdf(); };
  async function doBuild() {
    if (building || !mine.edit) return;
    building = true; drawBuild();
    await new Promise(r => setTimeout(r, 300));  // the last letters are still on their way
    try { gotBuild(await change(base + "/build", { name: me().name })); } catch (e) { building = false; drawBuild(); toast(e.message, true); }
  }
  function gotBuild(b) {
    building = false; if (build?.time && build.time === b.time) return drawBuild();
    build = b; if (b.ok) { pages = b.pages; stamp = Date.now(); }
    drawBuild(); markAll();
    if (!b.ok && !small()) show("pdf");
  }
  $("#build").onclick = () => { if (small()) show("pdf"); else if (side !== "pdf") show("pdf"); doBuild(); };

  /* ---- agent */
  const STAT = { accepted: ["Used", "good"], rejected: ["Not used", ""], outdated: ["Text has changed", "wait"], undone: ["Undone", ""] };
  function drawAgent() {
    const o = open(), old = sugg.filter(s => s.status !== "open").slice(-12).reverse(), last = chat.slice(-6).reverse(), text = $("#ask")?.value || "";
    const n = $("#openN"); n.hidden = !o.length; n.textContent = o.length;
    const one = s => `<article class="sug"><div class="row"><button class="link" type="button" data-go="${s.id}">${esc(s.file)}</button>${s.status !== "open" ? `<span class="tag ${STAT[s.status]?.[1]}">${STAT[s.status]?.[0] || s.status}${s.by && s.status === "accepted" ? ` by ${esc(s.by)}` : ""}</span>` : ""}</div><p>${esc(s.why)}</p>${s.warn ? `<p class="small warn">${esc(s.warn)}</p>` : ""}<div class="diff"><del>${esc(s.find)}</del><ins>${esc(s.replace) || "(removed)"}</ins></div>
      <div class="row">${s.status === "open" ? `<button class="primary" type="button" data-do="accept" data-s="${s.id}">Accept</button><button type="button" data-do="reject" data-s="${s.id}">Reject</button>` : s.status === "accepted" ? `<button type="button" data-do="undo" data-s="${s.id}">Undo</button>` : ""}</div></article>`;
    $("#p-agent").innerHTML = `<div class="b-ask"><p class="soft">The agent reads the paper and suggests changes. Nothing changes until a person accepts it.</p>
      <div class="row"><button type="button" data-ask="check" ${asking ? "disabled" : ""}>Check the paper</button><button type="button" data-ask="changes" ${asking ? "disabled" : ""}>Check what people changed</button>${build && !build.ok ? `<button type="button" data-ask="fix" ${asking ? "disabled" : ""}>Repair the build</button>` : ""}</div>
      <form id="askf"><label for="ask">Ask for a change</label><textarea id="ask" rows="3" placeholder="Make the abstract shorter. Keep all numbers.">${esc(text)}</textarea><div class="row"><button class="primary" ${asking ? "disabled" : ""}>${asking ? "The agent is reading…" : "Ask the agent"}</button><span class="small soft" id="picked" ${picked ? "" : "hidden"}>Only the selected text</span></div></form></div>
      ${o.length ? `<div class="b-tools"><h2>${plural(o.length, "suggestion")}</h2><span class="grow"></span>${o.length > 1 ? `<button type="button" data-do="accept" data-s="all">Accept all</button><button type="button" data-do="reject" data-s="all">Reject all</button>` : ""}</div>${o.map(one).join("")}` : ""}
      ${last.length ? `<h2>Answers</h2>${last.map(c => `<article class="sug"><p><b>${esc(c.name)}:</b> ${esc(c.ask)}</p><p>${esc(c.reply) || "No answer."}</p><p class="small soft">${ago(c.time)}. ${plural(c.edits, "suggestion")}${c.refused ? `, ${c.refused} more stopped by the safety checks` : ""}. ${esc(short(c.model || ""))}</p></article>`).join("")}` : ""}
      ${old.length ? `<details><summary>Earlier suggestions</summary>${old.map(one).join("")}</details>` : ""}`;
    $("#askf").onsubmit = e => { e.preventDefault(); if ($("#ask").value.trim()) ask("ask", $("#ask").value.trim()); else $("#ask").focus(); };
  }
  async function ask(mode, message = "") {
    if (asking) return;
    asking = true; drawAgent();
    try {
      await new Promise(r => setTimeout(r, 300));
      const r = await change(base + "/agent", { mode, message, selection: mode === "ask" ? picked : "", name: me().name });
      if ($("#ask") && mode === "ask") $("#ask").value = "";
      if (mode === "changes" && !r.edits.length) toast(r.reply || "Nothing to change");
    } catch (e) { toast(e.message, true); }
    asking = false; if (current()) drawAgent();
  }
  $("#p-agent").onclick = async e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.ask) ask(b.dataset.ask);
    if (b.dataset.go) { const s = sugg.find(x => x.id === b.dataset.go); if (file !== s.file) openFile(s.file); if (small()) show("text"); if (!openPaper.find(s.status === "accepted" ? s.replace : s.find)) toast("This text is not in the paper any more"); }
    if (b.dataset.do) {
      b.disabled = true;
      try { const r = await change(`${base}/suggestions/${b.dataset.s}/${b.dataset.do}`, { name: me().name }); if (r.failed) toast(`${plural(r.failed, "suggestion")} could not be used, because the text changed in the meantime`, true); } catch (er) { toast(er.message, true); }
    }
  };

  /* ---- references */
  $("#p-refs").innerHTML = `<form id="sf"><label for="sq">Find a paper<span class="hint">Searches arXiv, OpenAlex, Crossref and Semantic Scholar. A title, a topic, a DOI or an arXiv number.</span></label><div class="row nowrap"><input id="sq" type="search"><button class="primary">Search</button></div></form><div id="sr"></div>
    <details><summary>Add from Google Scholar</summary><p class="soft">Google Scholar does not let programs search it, so this part is by hand. Open Scholar, press Cite under the paper, then BibTeX, and paste the text here.</p><p style="margin:8px 0"><a id="gs" href="https://scholar.google.com/" target="_blank" rel="noopener">Open Google Scholar</a></p><textarea id="bt" rows="6" aria-label="BibTeX" placeholder="@article{...}"></textarea><button type="button" id="addb" style="margin-top:8px">Add to the paper</button></details>`;
  let found = [];
  const cite = async body => {
    const r = await change(base + "/cite", body), nat = formats.find(f => f.id === format)?.natbib;
    if (editing() && file.endsWith(".tex")) { openPaper.insert(`\\${nat ? "citep" : "cite"}{${r.keys.join(",")}}`); toast(r.added ? "Added to references.bib and cited at your cursor" : "This paper was in the list already. It is cited at your cursor."); }
    else toast(`In references.bib as ${r.keys.join(", ")}`);
  };
  $("#sq").oninput = () => { $("#gs").href = "https://scholar.google.com/scholar?q=" + encodeURIComponent($("#sq").value); };
  $("#sf").onsubmit = async e => {
    e.preventDefault(); const q = $("#sq").value.trim(); if (q.length < 3) return $("#sq").focus();
    $("#sr").innerHTML = `<p class="soft" ${wait}>Searching…</p>`;
    try {
      found = (await api("/api/search?q=" + encodeURIComponent(q))).papers;
      $("#sr").innerHTML = found.length ? found.map((x, i) => `<article class="sug"><h3>${esc(x.title)}</h3><p class="small soft">${esc(x.authors.slice(0, 3).join(", "))}${x.authors.length > 3 ? " and others" : ""}${x.year ? `, ${x.year}` : ""}${x.venue ? `, ${esc(x.venue)}` : ""}${x.citations ? `. Cited ${fmt(x.citations)} times` : ""}</p>${x.abstract ? `<details><summary>Abstract</summary><p>${esc(x.abstract)}</p></details>` : ""}<div class="row"><button type="button" class="primary" data-c="${i}">Cite</button>${x.arxiv || x.doi ? `<a href="${esc(x.arxiv ? "https://arxiv.org/abs/" + x.arxiv : "https://doi.org/" + x.doi)}" target="_blank" rel="noopener">Read it</a>` : ""}<a href="${esc(x.scholar)}" target="_blank" rel="noopener">Google Scholar</a></div></article>`).join("") : "<p>Nothing found. Try fewer words.</p>";
    } catch (er) { $("#sr").innerHTML = `<div class="error">${esc(er.message)}</div>`; }
  };
  $("#sr").onclick = async e => { const i = e.target.dataset.c; if (i == null) return; const { title, authors, year, venue, arxiv, doi } = found[i]; e.target.disabled = true; try { await cite({ title, authors, year, venue, arxiv, doi }); } catch (er) { toast(er.message, true); } e.target.disabled = false; };
  $("#addb").onclick = async () => { try { await cite({ bibtex: $("#bt").value }); $("#bt").value = ""; } catch (er) { toast(er.message, true); } };

  /* ---- versions */
  async function drawVersions() {
    const list = await api(base + "/versions").catch(() => []);
    if (!current()) return;
    $("#p-versions").innerHTML = `<div class="b-tools"><span class="soft">A version is kept at every build and before every big change.</span><span class="grow"></span><button type="button" id="keep">Save a version</button></div>${list.map(v => `<article class="sug" data-v="${v.id}"><p><b>${esc(v.label)}</b></p><p class="small soft">${esc(v.who)}, ${ago(v.time)}</p><div class="row"><button type="button" data-d="${v.id}">What changed since</button><button type="button" data-r="${v.id}">Go back to it</button></div><div class="v-diff"></div></article>`).join("")}`;
  }
  $("#p-versions").onclick = async e => {
    const b = e.target.closest("button"); if (!b) return;
    try {
      if (b.id === "keep") { const l = await askFor({ title: "Save a version", label: "What is it?", value: "Before my changes" }); if (l && !(await change(base + "/versions", { label: l, name: me().name })).saved) toast("Nothing changed since the last version"); drawVersions(); }
      if (b.dataset.d) { const box = $(".v-diff", b.closest("article")); if (box.innerHTML) { box.innerHTML = ""; return; } const { diff } = await api(`${base}/versions/${b.dataset.d}/diff`); box.innerHTML = diff ? `<pre class="udiff">${diff.split("\n").map(l => `<span class="${/^(\+\+\+|---)/.test(l) ? "h" : l[0] === "+" ? "a" : l[0] === "-" ? "d" : l[0] === "@" ? "h" : ""}">${esc(l) || " "}</span>`).join("")}</pre>` : `<p class="soft">Nothing. The text is the same as now.</p>`; }
      if (b.dataset.r && await askFor({ title: "Go back to this version?", text: "The text of now is saved as a version first, so you can return to it.", ok: "Go back" })) { await change(`${base}/versions/${b.dataset.r}/restore`, { name: me().name }); toast("The paper is back at that version"); }
    } catch (er) { toast(er.message, true); }
  };

  /* ---- bar */
  let drawShare = null;  // draws the share window again while it is open
  function drawRights() {
    bench.classList.toggle("reading", !mine.edit); $("#fmt").disabled = !mine.edit; $("#reads").hidden = mine.edit;
    $("#askEdit").disabled = mine.asks; $("#askEdit").textContent = mine.asks ? "You asked to edit" : "Ask to edit";
    const n = mine.owner ? members.filter(m => m.asks).length : 0; $("#asksN").hidden = !n; $("#asksN").textContent = n;
  }
  async function refreshPeople() {
    const r = await api(base + "/people").catch(() => null);
    if (!r || !current()) return;
    const could = mine.edit; ({ me: mine, people: members, link } = r);
    drawRights(); drawShare?.();
    if (could !== mine.edit) { toast(mine.edit ? "You can edit this paper now" : "You can only read this paper now"); start(); }
  }
  $("#askEdit").onclick = async () => { try { await change(base + "/ask-to-edit"); toast("The owner sees that you want to edit"); } catch (er) { toast(er.message, true); } };
  $("#share").onclick = async () => {
    await refreshPeople();
    const info = await api("/api/share").catch(() => ({})), here = /^(localhost|127\.)/.test(location.hostname);
    const site = here && info.network ? info.network + "/" : location.origin + location.pathname, owner = () => members.find(m => m.owner)?.name || "the owner";
    const d = document.createElement("dialog"); d.className = "ask-box share-box"; d.setAttribute("aria-label", "Share this paper");
    const row = m => {
      const you = m.id === mine.id, now = people.some(x => x.person === m.id), what = m.owner ? "Owner" : m.edit ? "Can edit" : "Can read";
      return `<li><i style="background:${esc(m.color)}">${esc([...m.name][0]?.toUpperCase() || "?")}</i><span><b>${esc(m.name)}${you ? " (you)" : ""}</b><small class="soft">${what}${m.share && !m.owner ? " and share" : ""}${now ? ". Here now" : ""}${m.asks ? '. <em class="warn">Asks to edit</em>' : ""}</small></span>
        ${mine.owner && !you ? `<label class="tick"><input type="checkbox" data-right="edit" data-m="${m.id}" ${m.edit ? "checked" : ""}>Edit</label><label class="tick"><input type="checkbox" data-right="share" data-m="${m.id}" ${m.share ? "checked" : ""}>Share</label><button class="quiet" type="button" data-out="${m.id}">Remove</button>` : you ? `<button class="quiet" type="button" id="sname">Change name</button>` : ""}</li>`;
    };
    drawShare = () => {
      const url = `${site}#/edit/${encodeURIComponent(pid)}/${link}`, at = document.activeElement?.dataset;
      d.innerHTML = `<h2>Share this paper</h2>
        ${link ? `<div><label for="slink">Invite link</label><div class="row nowrap"><input id="slink" readonly value="${esc(url)}"><button class="primary" type="button" id="scopy">Copy</button></div>
          <p class="small soft">${here && !info.network ? "This link opens on this computer only." : here ? "This link works for people in the same network, for example the same Wi-Fi." : "Send it to the people you want to invite."} Whoever opens it can read the paper. ${mine.owner ? "You decide below who may edit and who may invite others." : `${esc(owner())} decides who may edit.`}</p>
          ${mine.owner ? `<button class="quiet" type="button" id="snew">Make a new link</button>` : ""}</div>` : `<p class="soft">${esc(owner())} has not given you the right to share this paper.</p>`}
        ${link && here && !info.network ? `<details><summary>How can other people join?</summary><p><b>Everywhere:</b> put the app online for free, as the README explains. Then the link works for everybody you send it to.</p><p><b>In the same Wi-Fi:</b> stop the server and start it like this:</p><pre class="cmd">python -m uvicorn server.app:app --host 0.0.0.0 --port ${esc(location.port || "7860")}</pre></details>` : ""}
        <div><h3>People in this paper</h3><ul class="who">${members.map(row).join("")}<li><i class="bot">${icon("star")}</i><span><b>Agent</b><small class="soft">Suggests changes when somebody who can edit asks it</small></span></li></ul></div>
        <div class="row"><button type="button" id="sdone">Done</button></div>`;
      if (at?.m) $(`[data-right="${at.right}"][data-m="${at.m}"]`, d)?.focus();
    };
    drawShare(); document.body.append(d);
    d.onclose = () => { drawShare = null; d.remove(); };
    d.onclick = async e => {
      const t = e.target;
      if (t === d || t.id === "sdone") return d.close();
      if (t.id === "sname") { d.close(); return rename(); }
      try {
        if (t.id === "scopy") { const i = $("#slink", d); i.select(); try { await navigator.clipboard.writeText(i.value); } catch { document.execCommand("copy"); } t.textContent = "Copied"; }
        if (t.id === "snew" && await askFor({ title: "Make a new invite link?", text: "The old link stops working. People who are in the paper already stay.", ok: "Make a new link" })) { await change(base + "/link"); toast("The old link does not work any more"); }
        if (t.dataset.out) { const m = members.find(x => x.id === t.dataset.out); if (await askFor({ title: `Remove ${m.name}?`, text: "They cannot open the paper any more. The invite link is made new too, so the old one does not let them back in.", ok: "Remove" })) await change(`${base}/people/${m.id}`, null, "DELETE"); }
      } catch (er) { toast(er.message, true); }
    };
    d.onchange = async e => { const { right, m } = e.target.dataset; if (right) try { await change(`${base}/people/${m}`, { [right]: e.target.checked }); } catch (er) { e.target.checked = !e.target.checked; toast(er.message, true); } };
    d.showModal();
  };
  const rename = async () => { const n = await askFor({ title: "Your name", text: "Other people see it next to your cursor.", label: "Name", value: me().name }); if (n) { localStorage.setItem("myName", n); start(); } };
  $("#fmt").onchange = async e => {
    const f = formats.find(x => x.id === e.target.value), back = format || "";
    if (!f || !await askFor({ title: `Change to ${f.name}?`, text: `${formatNote(f)} The text stays, and the old version is kept.`, ok: "Change" })) { e.target.value = back; return; }
    try { await change(base + "/format", { format: f.id, name: me().name }); doBuild(); } catch (er) { e.target.value = back; toast(er.message, true); }
  };
  const drag = x => { const r = bench.getBoundingClientRect(); bench.style.setProperty("--text", Math.min(.75, Math.max(.25, (x - r.left - 180) / (r.width - 189)))); };
  $("#split").onpointerdown = e => { e.target.setPointerCapture(e.pointerId); e.target.onpointermove = m => drag(m.clientX); e.target.onpointerup = () => { e.target.onpointermove = null; }; };
  $("#split").onkeydown = e => { const d = { ArrowLeft: -40, ArrowRight: 40 }[e.key]; if (d) { e.preventDefault(); drag(e.target.getBoundingClientRect().left + d); } };
  $("#people").onclick = () => $("#share").click();

  /* ---- live connection */
  function start() {
    openPaper?.close();
    openPaper = PaperEditor.open({ url: (API || location.origin).replace(/^http/, "ws") + base + "/live", ...me(), person: myKey(), onEvent: event });
    ready = false;
  }
  function event(ev) {
    if (!current()) return;
    if (ev.type === "ready" && !ready) { ready = true; state("All changes saved"); openFile(file); if (small()) show("text"); }
    if (ev.type === "ready" || ev.type === "saved") state("All changes saved");
    if (ev.type === "offline") state("Not connected. Your changes are kept here and sent later.", true);
    if (ev.type === "people") people = ev.people, drawShare?.(), $("#people").innerHTML = ev.people.slice(0, 12).map(x => { const mine = x.id === openPaper.client, t = esc(x.name) + (mine ? " (you)" : ""); return `<button type="button" ${mine ? "data-me=1" : ""} style="background:${esc(x.color)}" title="${t}" aria-label="${t}">${esc([...x.name][0]?.toUpperCase() || "?")}</button>`; }).join("") + (ev.people.length > 12 ? `<span>+${ev.people.length - 12}</span>` : "");
    if (ev.type === "files") { files = ev.files; drawFiles(); if (!files.some(f => f.name === file)) openFile("main.tex"); }
    if (ev.type === "building") { building = true; drawBuild(); }
    if (ev.type === "build") gotBuild(ev.build);
    if (ev.type === "suggestions") { sugg = ev.suggestions; drawAgent(); markAll(); }
    if (ev.type === "agent") { asking = ev.busy; if (ev.chat) chat = ev.chat; drawAgent(); }
    if (ev.type === "versions" && side === "versions") drawVersions();
    if (ev.type === "format") { format = ev.format; $("#fmt").value = format; }
    if (ev.type === "reload") { toast("This paper was changed outside the editor. It is loaded again."); start(); }
    if (ev.type === "access") refreshPeople();
    if (ev.type === "joined" && mine.owner && ev.person !== mine.id) toast(`${ev.name} came in and can read. Open Share to let them edit.`);
    if (ev.type === "asks" && mine.owner) toast(`${ev.name} asks to edit. Open Share to decide.`);
    if (ev.type === "removed") noEntry("You are not in this paper any more", "The owner closed your access. Ask them for a new invite if this is a mistake.");
    if (ev.type === "missing") { closePaper(); location.hash = "#/edit"; toast("This paper is not on the server any more", true); }
  }
  $("#fname").textContent = file;
  drawFiles(); drawBuild(); drawAgent(); show("pdf"); if (small()) show("text"); drawRights();
  start(); refreshPeople();
}
