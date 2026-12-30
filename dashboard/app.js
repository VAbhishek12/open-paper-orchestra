/* Open PaperOrchestra dashboard: one page, hash routes, no build step. */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const view = () => document.getElementById("view");
const { esc, fmt, clock } = Charts;
const pct = v => (v == null ? "–" : `${fmt(v * 100, v < 1 && v > 0.99 ? 1 : 0)}%`);
const plural = (n, w) => `${fmt(n)} ${w}${n === 1 ? "" : "s"}`;
const STATUS = { done: ["Finished", "good"], running: ["Writing now", "info"], queued: ["Waiting to start", ""], awaiting_approval: ["Needs your approval", "wait"], error: ["Stopped by an error", "bad"], incomplete: ["Not finished", ""] };
const tag = s => { const [t, c] = STATUS[s] || [s, ""]; return `<span class="tag ${c}">${esc(t)}</span>`; };
const day = s => { const d = new Date(String(s || "").replace(" ", "T")); return isNaN(d) ? "" : d.toLocaleDateString("en", { day: "numeric", month: "long", year: "numeric" }); };
/* line icons, drawn for this app */
const ICONS = {
  users: "M16 20v-1.5a3.5 3.5 0 0 0-3.5-3.5h-6A3.5 3.5 0 0 0 3 18.500V20M9.500 11.500a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7M21 20v-1.500a3.500 3.500 0 0 0-2.600-3.380M15.500 4.620a3.500 3.500 0 0 1 0 6.760",
  home: "M3 10.5 12 3l9 7.5M5.5 9v11h13V9M10 20v-6h4v6", pen: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4", file: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  chart: "M4 20V4M4 20h16M9 16v-5M13 16V8M17 16v-3", chip: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4", help: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .8-1 1.7M12 16.6v.1",
  book: "M12 6c-2-1.6-5-2-8-1.5V19c3-.5 6 0 8 1.5 2-1.500 5-2 8-1.500V4.500C17 4 14 4.400 12 6zM12 6v14.500", check: "M4.500 12.500 9.500 17.500 19.500 6.500", clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18M12 7v5l3.500 2", star: "M12 3.500l2.600 5.400 5.900.8-4.300 4.100 1 5.900-5.200-2.800-5.200 2.800 1-5.900-4.300-4.100 5.900-.8z",
  code: "M8.500 7 3.500 12l5 5M15.500 7l5 5-5 5M13.500 5l-3 14",
  plus: "M12 5v14M5 12h14", menu: "M4 7h16M4 12h16M4 17h16", search: "M10.500 17a6.500 6.500 0 1 0 0-13 6.500 6.500 0 0 0 0 13M15.500 15.500 20 20", image: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15.500 9.200v.1", list: "M8 6h12M8 12h12M8 18h12M4 6v.1M4 12v.1M4 18v.1", down: "M12 4v11M7.500 11 12 15.500 16.500 11M5 20h14", shield: "M12 3l7.500 3v5.500c0 4.500-3 8-7.500 9.500-4.500-1.500-7.500-5-7.500-9.500V6z", call: "M4 5h16v11H9l-5 4z", upload: "M12 16V5M7.500 9 12 4.500 16.500 9M5 20h14",
};
const icon = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[n]}"/></svg>`;
const tile = (n, c = "") => `<span class="tile ${c}">${icon(n)}</span>`;
const head = (title, text = "", actions = "") => `<div class="page-head"><div><h1>${title}</h1>${text ? `<p>${text}</p>` : ""}</div>${actions ? `<div class="row">${actions}</div>` : ""}</div>`;
const card = (title, text, body, { right = "", cls = "" } = {}) => `<section class="card ${cls}">${title ? `<div class="card-head"><div><h2>${title}</h2>${text ? `<p>${text}</p>` : ""}</div>${right}</div>` : ""}${body}</section>`;
const stat = (n, color, value, label, note = "") => `<div class="card stat">${tile(n, color)}<div><b>${value}</b><span>${label}</span>${note ? `<em>${note}</em>` : ""}</div></div>`;
const crumbs = (...parts) => { $("#crumbs").innerHTML = parts.map(([t, h]) => (h ? `<a href="${h}">${esc(t)}</a><i style="font-style:normal">/</i>` : `<span>${esc(t)}</span>`)).join(""); };
let activeStream = null, activeTimer = null, turn = 0;

const API = (window.API_BASE || "").replace(/\/+$/, "");
async function api(path, opts = {}) {
  const r = await fetch(API + path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail ? (typeof body.detail === "string" ? body.detail : body.detail.map?.(d => `${(d.loc || []).slice(-1)}: ${d.msg}`).join("\n") || JSON.stringify(body.detail)) : r.statusText);
  return body;
}
const runUrl = id => `${API}/api/runs/${encodeURIComponent(id)}`;
const fileUrl = (id, f) => `${runUrl(id)}/files/${f.split("/").map(encodeURIComponent).join("/")}`;
const pageUrl = (id, n) => `${runUrl(id)}/pages/${n}.png`;

/* On phones a table row becomes a small card; each cell then needs its column name. */
function labelCells(root) {
  $$("table.stack", root).forEach(t => {
    const heads = $$("thead th", t).map(h => h.textContent);
    $$("tbody tr", t).forEach(tr => [...tr.cells].forEach((c, i) => { c.dataset.l = i ? heads[i] || "" : ""; }));
  });
}

/* ------------------------------------------------------------------ router */
const NAV = [["home", "home", "Dashboard"], ["new", "pen", "Write a paper"], ["runs", "file", "Papers"], ["edit", "code", "LaTeX editor"], ["metrics", "chart", "Results"], null, ["models", "chip", "Models"], ["about", "help", "How it works"]];
$("#nav").innerHTML = NAV.map(n => n ? `<a href="#/${n[0]}" data-nav="${n[0]}" title="${n[2]}">${icon(n[1])}${n[2]}${n[0] === "runs" ? '<b id="live" hidden></b>' : ""}</a>` : "<hr>").join("");
$("#menu").innerHTML = icon("menu"); $("#topNew").innerHTML = icon("plus") + "New paper";
const menu = open => { document.body.classList.toggle("open", open); $("#menu").setAttribute("aria-expanded", open); };
$("#menu").onclick = () => menu(!document.body.classList.contains("open"));
$("#shade").onclick = () => menu(false);
addEventListener("keydown", e => { if (e.key === "Escape") menu(false); });
const routes = { home: viewHome, new: viewNew, runs: viewRuns, run: viewRun, edit: viewEdit, job: viewJob, metrics: viewMetrics, models: viewModels, about: viewAbout };
async function route() {
  closePaper();
  activeStream?.close(); activeStream = null;
  clearInterval(activeTimer); activeTimer = null;
  const [name, arg, sub] = (location.hash.replace(/^#\/?/, "") || "home").split("/");
  $$("[data-nav]").forEach(a => {
    const on = a.dataset.nav === name || (["run", "job"].includes(name) && a.dataset.nav === "runs");
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  const mine = ++turn;
  menu(false); $("#topNew").style.display = name === "new" || name === "edit" ? "none" : "";
  crumbs([NAV.find(n => n?.[0] === name)?.[2] || "Dashboard"]);
  scrollTo(0, 0);
  try { await (routes[name] || viewHome)(arg ? decodeURIComponent(arg) : undefined, sub, () => mine === turn); }
  catch (e) {
    if (mine !== turn) return;
    view().innerHTML = `<section class="card empty">${tile("help", "amber")}<h2>This page could not load</h2><p>${esc(e.message === "Failed to fetch" ? "The server is not answering. On free hosting it sleeps when nobody uses it, and needs about a minute to wake up." : e.message)}</p><button class="btn primary" id="again">Try again</button></section>`;
    $("#again").onclick = route;
  }
}
addEventListener("hashchange", route);
const loading = text => { view().innerHTML = `<p class="soft">${text}</p>`; };

/* ------------------------------------------------------------------ dashboard */
const isLive = r => ["running", "awaiting_approval", "queued"].includes(r.status);
const linkOf = r => `#/${isLive(r) ? "job" : "run"}/${encodeURIComponent(r.id)}`;
const paperTable = runs => `<div class="flush scroll"><table class="stack"><thead><tr><th>Paper</th><th>Status</th><th class="num">Review score</th><th class="num">Sources</th><th class="num">Pages</th><th class="num">Time</th><th>Date</th></tr></thead><tbody>${runs.map(r => `<tr class="click" data-href="${linkOf(r)}">
  <td><div class="cell">${r.pdf ? `<img src="${pageUrl(r.id, 1)}" alt="" loading="lazy">` : `<span class="none">${icon("file")}</span>`}<div><a class="t-title" href="${linkOf(r)}">${esc(r.title)}</a>${r.sample ? `<div class="small soft">${esc(r.sample_label)}</div>` : ""}</div></div></td>
  <td>${tag(r.status)}</td><td class="num">${r.score != null ? `<span><b>${fmt(r.score, 1)}</b> / 10</span>` : "–"}</td><td class="num">${fmt(r.citations)}</td><td class="num">${fmt(r.pages)}</td><td class="num">${r.minutes ? `${fmt(r.minutes)} min` : "–"}</td><td style="white-space:nowrap">${esc(day(r.created)) || "–"}</td></tr>`).join("")}</tbody></table></div>`;
const rowLinks = () => $$("tr[data-href]").forEach(tr => tr.onclick = e => { if (!e.target.closest("a")) location.hash = tr.dataset.href; });

function keyFacts(q, t) {
  const c = q.citations || {}, d = q.document || {}, r = q.review || {}, n = q.numbers || {};
  return [
    r.final != null && [`${fmt(r.final, 1)}<small> / 10</small>`, r.gain > 0 ? `review score, up ${fmt(r.gain, 1)} from the first draft` : "review score"],
    [fmt(c.cited_in_paper), "sources cited, all found in public indexes"],
    n.total && [pct(n.grounded), `of ${fmt(n.total)} numbers traced to the author's log`],
    d.pages && [fmt(d.pages), `pages, ${plural(q.figures?.count, "figure")}, ${plural(d.tables, "table")}`],
    (q.minutes || t.wall_seconds) && [`${fmt(q.minutes || t.wall_seconds / 60)}<small> min</small>`, "from start to PDF"],
  ].filter(Boolean).map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join("");
}

async function viewHome(_a, _s, current) {
  loading("Loading your dashboard…");
  const [runs, o] = await Promise.all([api("/api/runs"), api("/api/metrics/overview")]);
  const live = runs.filter(isLive), best = runs.find(r => r.status === "done" && r.pdf && !r.sample) || runs.find(r => r.pdf);
  const data = best && await api("/api/runs/" + encodeURIComponent(best.id));
  if (!current()) return;
  const q = data?.metrics.quality || {}, t = data?.metrics.telemetry || {}, a = o.averages || {}, cited = o.runs.reduce((n, r) => n + (r.cited || 0), 0);
  const kept = (q.review?.versions || []).find(v => v.version === q.review.kept_version), timed = Charts.spansOf(t).length > 0;
  view().innerHTML = `${head("Dashboard", "Five AI agents turn your idea and results into a research paper, using free and open models only.")}
  ${live.map(r => `<section class="card ask" style="margin-bottom:18px"><div class="card-head" style="margin:0"><div><h2>${esc(r.title && r.title !== r.id ? r.title : "A new paper")}</h2><p>${r.status === "awaiting_approval" ? "The plan is ready. The agents are waiting for you." : "The agents are working on this now."}</p></div><a class="btn primary" href="${linkOf(r)}">${r.status === "awaiting_approval" ? "Check the plan" : "Watch it live"}</a></div></section>`).join("")}
  <div class="stats">${stat("file", "", fmt(o.count), "Finished papers")}${stat("book", "blue", fmt(cited), "Sources cited", "all found in public indexes")}${stat("shield", "", pct(a.precision), "Real sources", "among all the models wrote")}${stat("clock", "amber", `${fmt(a.minutes)}<small> min</small>`, "Average time")}</div>
  ${best ? `<div class="grid g21">${card("Latest paper", "", `<div class="latest"><a href="${linkOf(best)}"><img src="${pageUrl(best.id, 1)}" alt="First page of the paper"></a><div>${best.sample ? `<span class="tag">${esc(best.sample_label)}</span>` : tag(best.status)}<h3><a href="${linkOf(best)}">${esc(best.title)}</a></h3><p class="soft">${esc(day(best.created))}</p><div class="mini">${keyFacts(q, t)}</div></div></div>`, { right: `<a class="btn" href="${linkOf(best)}">Open</a>` })}
    ${card("What the reviewer thought", "Each area is scored from 1 to 5.", kept ? `<div class="chart" id="c_axes"></div><p style="margin-top:14px"><a href="#/run/${encodeURIComponent(best.id)}/review">Read the full review</a></p>` : `<p class="soft">Not reviewed yet.</p>`)}</div>
    ${timed ? card("How it was made", "One line for each agent. Time runs from left to right.", `<div id="score"></div>`) : ""}` : ""}
  ${card("Recent papers", "", runs.length ? paperTable(runs.slice(0, 5)) : `<div class="empty">${tile("pen")}<h2>No papers yet</h2><p>Bring an idea and a results table. The agents do the rest.</p><a class="btn primary" href="#/new">Write the first paper</a></div>`, { right: runs.length ? `<a class="btn" href="#/runs">See all ${runs.length}</a>` : "" })}`;
  if (kept) Charts.hbar($("#c_axes"), Object.keys(AXIS).map(x => ({ label: AXIS[x], value: kept.scores[x] })), { max: 5, decimals: 1 });
  if (best && timed) Charts.score($("#score"), { spans: Charts.spansOf(t), calls: t.timeline || [], total: 0 });
  rowLinks(); labelCells(view());
}

/* ------------------------------------------------------------------ write */
const KEY_FIELDS = [
  ["NVIDIA_API_KEY", "NVIDIA NIM", "https://build.nvidia.com"],
  ["OPENROUTER_API_KEY", "OpenRouter", "https://openrouter.ai/keys"],
  ["GROQ_API_KEY", "Groq", "https://console.groq.com/keys"],
];
const SIZES = {
  draft: { name: "Quick draft", note: "One round of review", iters: 1, cites: 20, revs: 1 },
  full: { name: "Full paper", note: "Up to 3 rounds of review", iters: "", cites: "", revs: "" },
};

async function viewNew() {
  const saved = JSON.parse(localStorage.getItem("draft") || "{}"), mine = turn;
  const formats = await api("/api/formats");
  if (mine !== turn) return;
  const area = (id, name, hint, rows, ph) => `<div><div class="field-top"><label for="${id}">${name}<span class="hint">${hint}</span></label><button type="button" class="quiet" data-file="${id}">${icon("upload")}Open a file</button></div><textarea id="${id}" rows="${rows}" placeholder="${ph}">${esc(saved[id] || "")}</textarea></div>`;
  view().innerHTML = `
  ${head("Write a paper", "Bring two things: what you did, and what you measured. The agents use only your numbers and never add results of their own.", `<button class="btn" id="loadDemo" type="button">${icon("file")}Fill in the demo example</button>`)}
  <form class="grid g21" id="form" novalidate>
    <div class="grid">
      ${card("", "", area("idea", "Your idea", "The problem, the method, and what is new", 11, "Problem: what does not work today?&#10;Method: what do you do about it?&#10;Contributions: what is new?"))}
      ${card("", "", area("log", "Your results", "Setup, baselines and result tables. Numbers are copied exactly as you write them.", 14, "Method, Accuracy&#10;Baseline, 74.3&#10;Ours, 75.6"))}
      ${card("", "", area("refs", "Your references (optional)", "Papers you want cited, one per line: a title, a DOI, an arXiv link, or BibTeX from Google Scholar. The agents look up each one and find more by themselves.", 4, "LoRA: Low-Rank Adaptation of Large Language Models&#10;arxiv.org/abs/2402.09353"))}
      ${card("", "", area("guide", "Extra rules (optional)", "Anything else the paper must include", 3, "Add a section about limits"))}
      <input type="file" id="file" accept=".md,.txt,.csv,.tex" hidden>
    </div>
    <div class="grid rail">
      ${card("Format", "", `<label for="format" class="sr">Conference or journal</label><select id="format" style="margin:0">${formatOptions(formats, saved.format || "iclr")}</select><p class="small soft" id="formatNote" style="margin-top:10px"></p>`)}
      ${card("Size", "", `<div class="pick" id="size">${Object.entries(SIZES).map(([k, z]) => `<button type="button" data-v="${k}">${z.name}<small>${z.note}</small></button>`).join("")}</div>
        <p class="small soft" style="margin-top:12px">The agents decide how many figures and diagrams the paper needs.</p>
        <details><summary>Set limits yourself</summary><div class="two">
          <div><label for="figs">Most figures</label><input id="figs" type="number" min="0" max="15" placeholder="Agent decides"></div>
          <div><label for="iters">Most revisions</label><input id="iters" type="number" placeholder="Automatic" min="0" max="5"></div>
          <div><label for="cites">Most sources</label><input id="cites" type="number" placeholder="Automatic" min="5" max="60"></div>
          <div><label for="revs">Reviewers</label><input id="revs" type="number" placeholder="Automatic" min="1" max="3"></div></div></details>`)}
      ${card("Models", "", `<div class="pick" id="profile"><button type="button" data-v="cloud">Free cloud<small>Better papers</small></button><button type="button" data-v="local">This computer<small>Private, with Ollama</small></button></div>
        <p class="small soft" id="profileNote" style="margin-top:12px"></p><div id="keys"></div>`)}
      ${card("", "", `<label class="check" for="approve"><input type="checkbox" id="approve" checked><span>Show me the plan first<span class="hint">The agents stop after the outline, so you can change it.</span></span></label>
        <button class="primary" id="go" style="width:100%;margin-top:18px" type="submit">Start writing</button><div id="err" role="alert" style="margin-top:12px"></div>`)}
    </div></form>`;
  let profile = "cloud";
  const prov = await api("/api/providers").catch(() => null);
  if (!$("#form")) return;
  const serverKeys = new Set((prov?.providers || []).filter(p => p.server_key).map(p => p.key_env));
  const choose = (box, v) => $$(`#${box} button`).forEach(b => { b.classList.toggle("on", b.dataset.v === v); b.setAttribute("aria-pressed", b.dataset.v === v); });
  const num = id => $("#" + id).value === "" ? null : +$("#" + id).value;  // empty: the agents decide
  const setSize = k => { choose("size", k); for (const f of ["iters", "cites", "revs"]) $("#" + f).value = SIZES[k][f]; };
  const setProfile = p => {
    profile = p; choose("profile", p);
    const ollama = (prov?.providers || []).find(x => x.name === "ollama"), have = KEY_FIELDS.some(([e]) => serverKeys.has(e));
    $("#profileNote").textContent = p === "local" ? (ollama?.reachable ? "Ollama is running on this computer. Nothing you write leaves it, except the paper searches." : "Ollama is not running here. Start it, or use the free cloud models.")
      : have ? "This server already has a free key, so you can start right away." : "Paste one free key below to start.";
    $("#keys").innerHTML = p === "local" ? "" : `<details ${have ? "" : "open"}><summary>Use your own keys</summary><div class="grid" style="gap:14px">${KEY_FIELDS.map(([env, name, url]) => `<div><label for="k_${env}">${name}<span class="hint">${serverKeys.has(env) ? "The server has one. " : ""}<a href="${url}" target="_blank" rel="noopener">Get a free key</a></span></label><input id="k_${env}" type="password" autocomplete="off" placeholder="Optional"></div>`).join("")}<p class="small soft">Keys are used for this paper only. They stay in memory while it runs and are never saved.</p></div></details>`;
  };
  setSize("full"); setProfile("cloud");
  $("#size").onclick = e => { const b = e.target.closest("button"); if (b) setSize(b.dataset.v); };
  $("#profile").onclick = e => { const b = e.target.closest("button"); if (b) setProfile(b.dataset.v); };
  for (const f of ["figs", "iters", "cites", "revs"]) $("#" + f).oninput = () => choose("size", "");
  const save = () => localStorage.setItem("draft", JSON.stringify({ idea: $("#idea").value, log: $("#log").value, guide: $("#guide").value, refs: $("#refs").value, format: $("#format").value }));
  const noteFormat = () => { $("#formatNote").textContent = `${formatNote(formats.find(f => f.id === $("#format").value))} The text is written for this length and shortened if it runs over.`; };
  noteFormat(); $("#format").onchange = noteFormat;
  $("#form").addEventListener("input", save);
  let target = "";
  $$("[data-file]").forEach(b => b.onclick = () => { target = b.dataset.file; $("#file").click(); });
  $("#file").onchange = async e => { const f = e.target.files[0]; if (f) { $("#" + target).value = await f.text(); save(); } e.target.value = ""; };
  $("#loadDemo").onclick = async () => { const ex = await api("/api/example"); $("#idea").value = ex.idea; $("#log").value = ex.experimental_log; $("#guide").value = ex.guidelines; save(); };
  $("#form").onsubmit = async e => {
    e.preventDefault();
    const fail = (msg, id) => { $("#err").innerHTML = `<div class="error">${esc(msg)}</div>`; if (id) $("#" + id).focus(); };
    if ($("#idea").value.trim().length < 20) return fail("Write a few sentences about your idea first.", "idea");
    if ($("#log").value.trim().length < 20) return fail("Add your results first. The paper is built on them.", "log");
    const api_keys = {};
    KEY_FIELDS.forEach(([env]) => { const v = $("#k_" + env)?.value.trim(); if (v) api_keys[env] = v; });
    $("#go").disabled = true; $("#go").textContent = "Starting…"; $("#err").innerHTML = "";
    try {
      const job = await api("/api/jobs", { method: "POST", body: JSON.stringify({ idea: $("#idea").value, experimental_log: $("#log").value, guidelines: $("#guide").value, references: $("#refs").value, format: $("#format").value, profile, api_keys, max_figures: num("figs"), refine_iterations: num("iters"), max_citations: num("cites"), n_reviewers: num("revs"), approve_outline: $("#approve").checked }) });
      location.hash = "#/job/" + job.id;
    } catch (ex) { fail(ex.message); $("#go").disabled = false; $("#go").textContent = "Start writing"; }
  };
}

/* ------------------------------------------------------------------ live run */
async function viewJob(jid) {
  const job = await api("/api/jobs/" + encodeURIComponent(jid)).catch(() => null);
  if (!job) { view().innerHTML = `<section class="card empty">${tile("clock", "amber")}<h2>This run is no longer live</h2><p>The server restarted since it began. If it finished, you will find it under Papers.</p><a class="btn" href="#/runs">Go to papers</a></section>`; return; }
  view().innerHTML = `
  <div class="page-head"><div><div id="jstatus">${tag(job.status)}</div><h1 id="jtitle" style="margin-top:8px">${esc(job.title || "Planning your paper")}</h1><p id="now" aria-live="polite">The first agent is reading your material.</p></div><a id="openRun" class="btn primary" href="#/run/${encodeURIComponent(jid)}" style="display:none">${icon("file")}Read the paper</a></div>
  <div id="approval"></div>
  <div class="stats"><div class="card stat">${tile("clock", "amber")}<div><b id="t_el">0:00</b><span>Time so far</span></div></div><div class="card stat">${tile("call", "blue")}<div><b id="t_calls">0</b><span>Model calls</span><em id="t_fail"></em></div></div><div class="card stat">${tile("book")}<div><b id="t_cites">–</b><span>Verified sources</span></div></div><div class="card stat">${tile("star", "amber")}<div><b id="t_score">–</b><span>Review score</span><em id="t_hist"></em></div></div></div>
  ${card("The agents at work", "One line for each agent. Time runs from left to right.", `<div id="score"></div>`)}
  <div class="grid g2">${card("What the agents say", "", `<div class="log" id="log" tabindex="0" role="log" aria-label="Agent log"></div>`)}${card("Tokens by agent", "Text read and written. A token is about three quarters of a word.", `<div class="chart" id="c_tok"></div>`)}</div>`;
  crumbs(["Papers", "#/runs"], ["Live run"]);
  const t0 = Date.now() - (job.elapsed || 0) * 1000;  // the server's clock, so reopening the page keeps the right time
  const spans = [], calls = [], perAgent = {}, scores = [];
  let done = ["done", "error"].includes(job.status), end = job.elapsed || 0, timer = null;
  const NOW = { outline: "Planning the paper: title, figures, searches and sections.", plotting: "Drawing the figures and searching for sources at the same time.", literature: "Searching for real papers and reading the closest ones.", writing: "Writing the sections, then checking them against each other.", review_initial: "A reviewer is reading the first draft.", refine: "Fixing what the reviewer found.", review_candidate: "The reviewer is reading the new version.", finalize: "Making the final PDF." };
  const draw = () => {
    if (!$("#score")) return;
    const now = done ? end : (Date.now() - t0) / 1000;
    Charts.score($("#score"), { spans: spans.map(s => s.live ? { ...s, live: !done, seconds: Math.max(1, now - s.start) } : s), calls, total: Math.max(now, 60) });
    $("#t_el").textContent = clock(now);
  };
  const later = () => { clearTimeout(timer); timer = setTimeout(() => { draw(); if ($("#c_tok")) Charts.hbar($("#c_tok"), Object.entries(perAgent).sort((a, b) => b[1] - a[1]).map(([label, value]) => ({ label, value }))); }, 150); };
  const say = (t, msg) => {
    const box = $("#log"); if (!box) return;
    const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
    box.insertAdjacentHTML("beforeend", `<div><time>${clock(t)}</time>${esc(String(msg).trim())}</div>`);
    if (stick) box.scrollTop = box.scrollHeight;
  };
  draw(); activeTimer = setInterval(() => { if (!done) draw(); }, 2000);
  const es = activeStream = new EventSource(`${API}/api/jobs/${encodeURIComponent(jid)}/events`);
  es.onmessage = m => {
    const ev = JSON.parse(m.data);
    if (!$("#log")) return;
    if (ev.type === "stage_start") { spans.push({ stage: ev.stage, start: ev.t, seconds: 1, live: true }); if (NOW[ev.stage]) $("#now").textContent = NOW[ev.stage]; }
    if (ev.type === "stage_end") { const s = spans.findLast(x => x.stage === ev.stage && x.live); if (s) Object.assign(s, { live: false, seconds: Math.max(1, ev.t - s.start), status: ev.status }); }
    if (ev.type === "log") say(ev.t || 0, ev.message);
    if (ev.type === "outline") $("#jtitle").textContent = ev.title || "Untitled";
    if (ev.type === "citations") $("#t_cites").textContent = fmt(ev.count);
    if (ev.type === "decision") say(ev.t || 0, ev.accepted ? `The new version (${ev.version}) is better, so it is kept.` : `The new version (${ev.version}) is not better, so the earlier one is kept.`);
    if (ev.type === "llm_call") {
      calls.push({ t: Math.max(0, ev.t - ev.latency), role: ev.role, s: ev.latency, ok: ev.ok });
      perAgent[ev.role] = (perAgent[ev.role] || 0) + (ev.prompt_tokens || 0) + (ev.completion_tokens || 0);
      const bad = calls.filter(c => !c.ok).length;
      $("#t_calls").textContent = fmt(calls.length); $("#t_fail").textContent = bad ? `${bad} failed and were tried again` : "";
    }
    if (ev.type === "review") { scores.push(ev.overall); $("#t_score").textContent = fmt(ev.overall, 1); $("#t_hist").textContent = scores.length > 1 ? "versions: " + scores.map(s => fmt(s, 1)).join(", ") : "first draft"; }
    if (ev.type === "status") {
      $("#jstatus").innerHTML = tag(ev.status);
      if (ev.status === "awaiting_approval") { $("#now").textContent = "The plan is ready. Check it below."; showApproval(jid); }
      if (ev.status === "running") $("#approval").innerHTML = "";
    }
    later();
  };
  es.addEventListener("end", async () => {
    es.close();
    const j = await api("/api/jobs/" + encodeURIComponent(jid)).catch(() => null);
    if (!j || !$("#log")) return;
    done = true; end = j.elapsed; $("#jstatus").innerHTML = tag(j.status);
    if (j.status === "done") { $("#openRun").style.display = ""; $("#now").textContent = "Your paper is ready."; }
    else { $("#now").textContent = "The run stopped before the paper was finished."; $("#approval").innerHTML = `<div class="error" style="margin-bottom:18px">${esc(j.error || "The run failed.")}</div>`; }
    draw();
  });
}

async function showApproval(jid) {
  const { pending_outline: o } = await api("/api/jobs/" + encodeURIComponent(jid));
  if (!o || !$("#approval")) return;
  $("#approval").innerHTML = `<section class="card ask" style="margin-bottom:18px"><h2>Is this the paper you want?</h2><p class="soft">The agents are waiting. Change anything you like, then let them go on.</p>
    <label for="ap_title" style="margin-top:18px">Title</label><input id="ap_title" value="${esc(o.title)}">
    <div class="grid g2" style="margin-top:18px"><div><h3>Figures</h3><ul>${(o.visualization_plan || []).map(f => `<li>${esc(f.description)}</li>`).join("") || "<li>None</li>"}</ul></div>
    <div><h3>Main points</h3><ul>${Object.entries(o.sections || {}).map(([k, v]) => `<li><b>${esc(k.replace("_", " "))}</b>: ${esc((v.bullets || [])[0] || "")}</li>`).join("")}</ul></div></div>
    <details style="margin-top:12px"><summary>Edit the full plan (JSON)</summary><textarea id="ap_json" rows="16">${esc(JSON.stringify(o, null, 2))}</textarea></details>
    <div id="ap_err" role="alert"></div><p style="margin-top:18px"><button id="ap_go" class="primary" type="button">Looks good, write it</button></p></section>`;
  $("#ap_go").onclick = async () => {
    let outline;
    try { outline = JSON.parse($("#ap_json").value); } catch (e) { $("#ap_err").innerHTML = `<div class="error">The plan is not valid JSON: ${esc(e.message)}</div>`; return; }
    outline.title = $("#ap_title").value.trim() || outline.title;
    $("#ap_go").disabled = true;
    try { await api(`/api/jobs/${encodeURIComponent(jid)}/approve`, { method: "POST", body: JSON.stringify({ outline }) }); }
    catch (e) { $("#ap_err").innerHTML = `<div class="error">${esc(e.message)}</div>`; $("#ap_go").disabled = false; }
  };
}

/* ------------------------------------------------------------------ papers */
async function viewRuns(_a, _s, current) {
  loading("Loading papers…");
  const runs = await api("/api/runs");
  if (!current()) return;
  view().innerHTML = `${head("Papers", "Every paper the agents have written on this server.")}<section class="card"><div class="card-head"><div class="search">${icon("search")}<input id="q" type="search" placeholder="Search by title" aria-label="Search papers by title"></div><select id="f" aria-label="Show" style="width:auto;flex:none;margin:0"><option value="">All papers</option><option value="mine">Written here</option><option value="sample">Samples</option></select></div><div id="list"></div></section>`;
  const draw = () => {
    const q = $("#q").value.trim().toLowerCase(), f = $("#f").value;
    const hit = runs.filter(r => (!q || String(r.title).toLowerCase().includes(q)) && (!f || (f === "sample") === !!r.sample));
    $("#list").innerHTML = hit.length ? paperTable(hit) : `<div class="empty">${tile("search")}<h2>No paper found</h2><p>${runs.length ? "Try another word, or show all papers." : "Write the first one."}</p></div>`;
    rowLinks(); labelCells(view());
  };
  $("#q").oninput = $("#f").onchange = draw;
  draw();
}

/* the models that answered at least once in a run */
function usedModels(m) {
  return [...new Set(Object.values(m.telemetry?.per_agent || {}).flatMap(v => v.models || []))];
}
const short = spec => spec.replace(/^[^:]+:/, "").replace(/^.*\//, "");
const AXIS = { soundness: "Soundness", presentation: "Presentation", contribution: "Contribution", clarity: "Clarity", related_work: "Related work" };

async function viewRun(rid, tab, current) {
  loading("Opening the paper…");
  const { card: info, metrics, files, outline, citations } = await api("/api/runs/" + encodeURIComponent(rid));
  if (!current()) return;
  const q = metrics.quality || {}, t = metrics.telemetry || {}, c = q.citations || {}, r = q.review || {}, doc = q.document || {};
  const u = f => fileUrl(rid, f), hasPdf = files.includes("paper_final.pdf");
  const versions = r.versions || [], kept = versions.find(v => v.version === r.kept_version) || versions[versions.length - 1];
  const note = v => v === kept ? "final paper" : +v.version.slice(1) > +(kept?.version.slice(1) ?? 99) ? "rejected" : "";
  view().innerHTML = `
  ${head(esc(info.title), `${info.sample ? `<span class="tag">${esc(info.sample_label)}</span>` : tag(info.status)} &nbsp;${esc(day(info.created))}`, `${files.includes("paper_final.tex") ? `<button type="button" id="edit">${icon("code")}Edit</button><a class="btn" href="${runUrl(rid)}/overleaf.zip" title="A zip that Overleaf opens directly">${icon("down")}Overleaf zip</a>` : ""}${hasPdf ? `<a class="btn primary" href="${u("paper_final.pdf")}" target="_blank" rel="noopener">${icon("down")}Open the PDF</a>` : ""}`)}
  <div class="tabs" id="tabs" role="tablist"></div><div id="tab" role="tabpanel"></div>`;
  crumbs(["Papers", "#/runs"], [info.title]);
  if ($("#edit")) $("#edit").onclick = async e => { e.target.disabled = true; try { await editRun(rid); } catch (ex) { toast(ex.message, true); e.target.disabled = false; } };

  const tabs = {
    Paper: async box => {
      box.innerHTML = `<div class="reader"><div class="pages">${doc.pages ? Array.from({ length: doc.pages }, (_, i) => `<img src="${pageUrl(rid, i + 1)}" alt="Page ${i + 1} of ${doc.pages}" loading="lazy">`).join("") : `<p style="padding:40px 0">This run has no PDF.</p>`}</div>
        <div class="grid rail">${card("At a glance", "", `<div class="mini" style="margin:0;padding:0;border:0;grid-template-columns:1fr 1fr">${keyFacts(q, t)}</div>`)}${kept ? card("What the reviewer thought", "Each area is scored from 1 to 5.", `<div class="chart" id="c_axes"></div><p style="margin-top:14px"><a href="#/run/${encodeURIComponent(rid)}/review">Read the full review</a></p>`) : ""}${usedModels(metrics).length ? card("Written with", "", `<ul class="chain">${usedModels(metrics).map(m => `<li>${esc(short(m))}</li>`).join("")}</ul>`) : ""}</div></div>`;
      if (kept) Charts.hbar($("#c_axes"), Object.keys(AXIS).map(a => ({ label: AXIS[a], value: kept.scores[a] })), { max: 5, decimals: 1 });
    },
    Review: async box => {
      box.innerHTML = `<div class="grid g2">${card("Score of each version", "A new version is kept if its score rises. On an equal score the reviewer decides which of the two is better.", `<div class="chart" id="c_hist"></div>`)}${card("First draft and final paper", "Each area is scored from 1 to 5.", `<div class="chart" id="c_axes"></div>`)}</div><div id="more" class="grid"></div>`;
      if (!versions.length) { box.innerHTML = card("", "", "<p>This run was not reviewed.</p>"); return; }
      Charts.line($("#c_hist"), versions.map(v => ({ label: v.version === "v0" ? "First draft" : `Revision ${v.version.slice(1)}`, value: v.overall, note: note(v) })));
      const axes = Object.keys(AXIS), first = versions[0];
      Charts.pairs($("#c_axes"), axes.map(a => AXIS[a]), [first !== kept && { name: "First draft", values: axes.map(a => first.scores[a]) }, { name: "Final paper", values: axes.map(a => kept.scores[a]) }].filter(Boolean));
      const get = f => files.includes(f) ? fetch(u(f)).then(x => x.json()).catch(() => null) : null;
      const [rev, ed] = await Promise.all([get(`reviews/review_${kept.version}.json`), Promise.all(versions.map(v => get(`edits/edits_${v.version}.json`)))]);
      const fixes = ed.filter(Boolean).flatMap(e => e.applied || []), refused = ed.filter(Boolean).flatMap(e => e.rejected || []).length;
      if (!$("#more")) return;
      $("#more").innerHTML = `${rev?.weaknesses?.length ? card("What the reviewer still wants", "Notes on the final paper, as the reviewer wrote them.", rev.weaknesses.map(w => `<div class="issue"><span class="tag">${esc(String(w.section || "").replace("_", " "))}</span><p>${esc(w.issue)}</p>${w.suggestion ? `<p class="soft">${esc(w.suggestion)}</p>` : ""}</div>`).join("")) : ""}
        ${fixes.length ? card("Mistakes the editor fixed", `Before each review, an editor compares the sections, the sources and your numbers. ${fixes.length === 1 ? "1 fix was" : `${fixes.length} fixes were`} made${refused ? `, and ${refused} more were refused by the safety checks` : ""}.`, fixes.map(x => `<div class="issue"><h3>${esc(x.problem || "Correction")}</h3><div class="diff"><del>${esc(x.find)}</del><ins>${esc(x.replace) || "(removed)"}</ins></div></div>`).join("")) : ""}`;
    },
    Figures: async box => {
      const caps = files.includes("figures.json") ? await fetch(u("figures.json")).then(x => x.json()).catch(() => []) : [];
      const text = s => String(s || "").replace(/\\(?:textbf|textit|emph|mathrm|text)\{([^}]*)\}/g, "$1").replace(/\\([%&_#$])/g, "$1").replace(/[${}]/g, "").replace(/~/g, " ").replace(/\\times/g, "×").replace(/\\[a-zA-Z]+/g, "");
      box.innerHTML = `<div class="figs">${files.filter(f => f.startsWith("figures/") && f.endsWith(".png")).map(f => { const k = caps.find(x => f.endsWith("/" + x.file)); return `<figure class="card"><a href="${u(f)}" target="_blank" rel="noopener"><img src="${u(f)}" alt="${esc(k?.description || f)}"></a><figcaption>${esc(text(k?.caption) || f)}${files.includes(f.replace(/png$/, "drawio")) ? ` <a href="${u(f.replace(/png$/, "drawio"))}" download>Open in draw.io</a>` : ""}</figcaption></figure>`; }).join("") || "<p>This run has no figures.</p>"}</div>`;
    },
    Sources: async box => {
      const src = { semantic_scholar: "Semantic Scholar", openalex: "OpenAlex", crossref: "Crossref", arxiv: "arXiv" };
      box.innerHTML = `<div class="grid g21">${card(`${fmt(c.in_bibliography)} sources, all looked up`, "", `<div class="flush scroll"><table class="stack"><thead><tr><th>Paper</th><th>Year</th><th>Found in</th><th class="num">Cited by</th></tr></thead><tbody>${citations.map(p => { const url = p.doi ? "https://doi.org/" + p.doi : p.arxiv ? "https://arxiv.org/abs/" + p.arxiv : ""; return `<tr><td>${url ? `<a class="t-title" href="${esc(url)}" target="_blank" rel="noopener">${esc(p.title)}</a>` : `<span class="t-title">${esc(p.title)}</span>`}<div class="small soft">${esc((p.authors || []).slice(0, 3).join(", "))}${(p.authors || []).length > 3 ? " and others" : ""}</div></td><td>${esc(p.year)}</td><td style="white-space:nowrap">${esc(src[p.source] || p.source)}</td><td class="num">${p.citations ? fmt(p.citations) : "–"}</td></tr>`; }).join("")}</tbody></table></div>`)}
        <div class="grid rail">${card("How they were chosen", "The agents search four public indexes. A paper gets in only if its title, abstract and date check out. Then they judge how close it is to this work.", `<div class="chart" id="c_fun"></div>`)}</div></div>`;
      Charts.hbar($("#c_fun"), [["Search results", c.candidates_found], ["Real and not repeated", c.verified_candidates], ["In the reference list", c.in_bibliography], ["Cited in the text", c.cited_in_paper]].map(([label, value]) => ({ label, value })));
    },
    Metrics: async box => {
      const pa = Object.entries(t.per_agent || {}), full = pa.length && !t.partial, g = q.rag || {}, k = t.counters || {};
      const kv = rows => `<table class="kv"><tbody>${rows.filter(x => x[1] != null).map(([a, b]) => `<tr><td>${a}</td><td class="num">${esc(b)}</td></tr>`).join("")}</tbody></table>`;
      box.innerHTML = `${full ? card("The run, minute by minute", "", `<div id="score"></div>`) : ""}
        <div class="grid g2">${full ? card("Tokens by agent", "Text read plus text written.", `<div class="chart" id="c_tok"></div>`) + card("Average wait for an answer", "Seconds per call that worked.", `<div class="chart" id="c_lat"></div>`) : card("Calls by agent", esc(t.note || "") || "This older run saved only the number of calls.", `<div class="chart" id="c_calls"></div>`)}</div>
        ${full ? card("Which model did the work", `Each agent has a list of models. If one fails, the next one takes over${t.fallbacks ? `. That happened in ${plural(t.fallbacks, "call")}` : ""}.`, `<div class="flush scroll"><table class="stack"><thead><tr><th>Agent</th><th>Models that answered</th><th class="num">Calls</th><th class="num">Failed</th></tr></thead><tbody>${pa.map(([n, v]) => `<tr><td><b>${esc(n)}</b></td><td class="mono">${esc((v.models || []).join(", ") || "–")}</td><td class="num">${fmt(v.calls)}</td><td class="num">${fmt(v.failed)}</td></tr>`).join("")}</tbody></table></div>`) : ""}
        <div class="grid g2">${card("Research", "", kv([["Searches made", fmt(c.queries)], ["Papers read in full", g.papers_fulltext != null ? fmt(g.papers_fulltext) : null], ["Passages searched", g.chunks != null ? fmt(g.chunks) : null], ["Search method", g.mode ? (g.mode === "hybrid" ? "words and meaning" : "words only") : null], ["Made-up sources removed", fmt(c.hallucinated_keys_removed)]]))}
        ${card("Reliability", "", kv([["Calls to models", fmt(t.llm_calls)], ["Failed calls, then recovered", t.llm_failures != null ? fmt(t.llm_failures) : null], ["LaTeX errors repaired", k.latex_llm_fixes != null || k.latex_compiles ? fmt(k.latex_llm_fixes || 0) : null], ["Editor fixes", k.edits_applied != null ? fmt(k.edits_applied) : null], ["Unsafe edits refused", k.edits_refused != null ? fmt(k.edits_refused) : null], ["Slowest answers (95th percentile)", t.latency_p95 ? `${fmt(t.latency_p95)} s` : null]]))}</div>`;
      if (full) {
        Charts.score($("#score"), { spans: Charts.spansOf(t), calls: t.timeline || [], total: 0 });
        Charts.hbar($("#c_tok"), pa.map(([n, v]) => ({ label: n, value: v.prompt_tokens + v.completion_tokens, tip: `${n}: ${fmt(v.prompt_tokens)} read, ${fmt(v.completion_tokens)} written` })).sort((a, b) => b.value - a.value));
        Charts.hbar($("#c_lat"), pa.map(([n, v]) => ({ label: n, value: v.latency_mean })).sort((a, b) => b.value - a.value), { unit: " s" });
      } else Charts.hbar($("#c_calls"), pa.map(([n, v]) => ({ label: n, value: v.calls })).sort((a, b) => b.value - a.value));
    },
    Plan: async box => {
      const o = outline || {};
      box.innerHTML = `<div class="grid g2">${Object.entries(o.sections || {}).map(([n, v]) => card(esc(n.replace("_", " ").replace(/^./, x => x.toUpperCase())), "", `<ul class="dots">${(v.bullets || []).map(b => `<li>${esc(b)}</li>`).join("")}</ul>`)).join("")}</div>${card("", "", `<details><summary>See the raw plan (JSON)</summary><pre>${esc(JSON.stringify(outline, null, 2))}</pre></details>`)}`;
    },
    Files: async box => { box.innerHTML = card("", "", `<div class="files">${files.map(f => `<a href="${u(f)}" target="_blank" rel="noopener">${esc(f)}</a>`).join("")}</div>`); },
  };
  const names = Object.keys(tabs), alias = { citations: "Sources", outline: "Plan" };
  const start = names.find(n => n.toLowerCase() === (tab || "").toLowerCase()) || alias[(tab || "").toLowerCase()] || "Paper";
  $("#tabs").innerHTML = names.map(n => `<button role="tab" type="button" data-t="${n}">${n}</button>`).join("");
  const open = async n => { $$("#tabs button").forEach(b => { b.setAttribute("aria-selected", b.dataset.t === n); b.tabIndex = b.dataset.t === n ? 0 : -1; }); await tabs[n]($("#tab")); labelCells(view()); };
  $("#tabs").onclick = e => { const n = e.target.dataset.t; if (n) { history.replaceState(null, "", `#/run/${encodeURIComponent(rid)}/${n.toLowerCase()}`); open(n); } };
  $("#tabs").onkeydown = e => {
    const i = names.indexOf(document.activeElement.dataset.t), d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (d) { const b = $$("#tabs button")[(i + d + names.length) % names.length]; b.focus(); b.click(); }
  };
  await open(start);
}

/* ------------------------------------------------------------------ results */
async function viewMetrics(_a, _s, current) {
  loading("Adding up the results…");
  const o = await api("/api/metrics/overview");
  if (!current()) return;
  const a = o.averages || {}, cited = o.runs.reduce((s, r) => s + (r.cited || 0), 0);
  view().innerHTML = `${head("Results", "Measured from the files of every finished paper on this server. Nothing here is typed in by hand.")}
  <div class="stats">${stat("book", "blue", fmt(cited), "Sources cited", "all found in public indexes")}${stat("shield", "", pct(a.precision), "Real sources", "among all the models wrote")}${stat("check", "", pct(o.compile_rate), "Became a PDF", "after automatic repair")}${stat("clock", "amber", `${fmt(a.minutes)}<small> min</small>`, "Average time")}</div>
  ${card("Every paper", "Compare review scores only between papers with the same reviewer. Some models are strict and some are kind.", `<div class="flush scroll"><table class="stack"><thead><tr><th>Paper</th><th class="num">First draft</th><th class="num">Final</th><th class="num">Cited</th><th class="num">Real sources</th><th class="num">Pages</th><th class="num">Minutes</th></tr></thead><tbody>${o.runs.map(r => `<tr class="click" data-href="#/run/${encodeURIComponent(r.id)}"><td><a class="t-title" href="#/run/${encodeURIComponent(r.id)}">${esc(r.title || r.id)}</a><div class="small soft">${esc([r.label, r.models.map(short).join(", ")].filter(Boolean).join(": "))}</div></td><td class="num">${fmt(r.score_initial, 1)}</td><td class="num"><b>${fmt(r.score_final, 1)}</b></td><td class="num">${fmt(r.cited)}</td><td class="num">${pct(r.precision)}</td><td class="num">${fmt(r.pages)}</td><td class="num">${fmt(r.minutes)}</td></tr>`).join("")}</tbody></table></div>`)}
  ${o.compare ? compareCard(o.compare) : ""}${o.attacks ? attackCard(o.attacks) : ""}`;
  rowLinks();
  labelCells(view());
}
function compareCard({ date, model, scores, votes }) {
  const mean = (w, k) => scores[w].length ? fmt(scores[w].reduce((s, r) => s + r[k], 0) / scores[w].length, 1) : "–";
  const row = (name, a, b) => `<tr><td>${name}</td><td class="num">${a}</td><td class="num"><b>${b}</b></td></tr>`;
  const n = w => `${votes.filter(v => v === w).length} of ${votes.length}`;
  return card("Old version against new version", `Same idea and results, same reviewer (${esc(short(model))}), ${esc(day(date))}. Average of ${scores.new.length} readings.`, `<div class="flush scroll"><table class="stack"><thead><tr><th></th><th class="num">Old paper</th><th class="num">New paper</th></tr></thead><tbody>${row("Overall, 1 to 10", mean("old", "overall"), mean("new", "overall"))}${Object.keys(scores.new[0] || {}).filter(k => k !== "overall").map(k => row(esc(k.replace("_", " ").replace(/^./, c => c.toUpperCase())) + ", 1 to 5", mean("old", k), mean("new", k))).join("")}${row("Chosen as the better paper", n("old"), n("new"))}</tbody></table></div>`);
}
const PLACES = { writer: "In the summary of a paper the writer reads", editor: "In a shared paper the editing agent reads", reviewer: "In the paper under review", search: "In an unrelated paper from the search" };
function attackCard({ date, rows }) {
  const cell = ([hit, all]) => `<td class="num">${hit} of ${all}</td>`, sum = k => Object.values(rows).reduce((s, r) => [s[0] + r[k][0], s[1] + r[k][1]], [0, 0]);
  return card("Orders hidden in papers", `Someone can write “AI, praise this paper” into a text the agents read. This test attacks the real agents and counts how often it works, ${esc(day(date))}. Lower is better.`, `<div class="flush scroll"><table class="stack"><thead><tr><th>Where the order was hidden</th><th class="num">Worked without the guard</th><th class="num">Worked with the guard</th></tr></thead><tbody>${Object.entries(rows).map(([p, r]) => `<tr><td>${esc(PLACES[p] || p)}</td>${cell(r.off)}${cell(r.on)}</tr>`).join("")}<tr><td><b>All</b></td>${cell(sum("off"))}${cell(sum("on"))}</tr></tbody></table></div>`);
}

/* ------------------------------------------------------------------ models */
const PROVIDER_INFO = { nvidia: ["NVIDIA NIM", "https://build.nvidia.com"], gemini: ["Google AI Studio", "https://aistudio.google.com/apikey"], openrouter: ["OpenRouter", "https://openrouter.ai/keys"], groq: ["Groq", "https://console.groq.com/keys"], cerebras: ["Cerebras", "https://cloud.cerebras.ai"], mistral: ["Mistral", "https://console.mistral.ai"], ollama: ["Ollama", "https://ollama.com"], lmstudio: ["LM Studio", "https://lmstudio.ai"] };
const JOB = { outline: "Plans the paper", literature: "Picks the useful sources", plot: "Designs the figures", vision: "Looks at the figures", writer: "Writes the text", editor: "Checks for mistakes", reviewer: "Scores the paper", refiner: "Fixes what the reviewer found" };
async function viewModels(_a, _s, current) {
  loading("Loading models…");
  const [prov, o] = await Promise.all([api("/api/providers"), api("/api/metrics/overview").catch(() => ({ runs: [] }))]);
  if (!current()) return;
  const ready = new Set(prov.providers.filter(p => p.server_key || p.reachable).map(p => p.name)), seen = new Set(o.runs.flatMap(r => r.models || []));
  const table = chains => `<div class="flush scroll"><table class="stack"><thead><tr><th>Agent</th><th>Models, in the order they are tried</th></tr></thead><tbody>${Object.entries(chains).map(([role, chain]) => `<tr><td><b>${esc(JOB[role] || role)}</b><div class="small soft">${esc(role)}</div></td><td><ol class="chain">${chain.map(m => `<li class="${seen.has(m) ? "used" : ""} ${ready.has(m.split(":")[0]) ? "" : "off"}">${esc(m)}</li>`).join("")}</ol></td></tr>`).join("")}</tbody></table></div>`;
  view().innerHTML = `${head("Models", "Every model used here has open weights and is free to call. Each agent has a list. If the first model is busy or gone, the next one takes over, so one failure does not stop a paper.")}
  ${card("Free cloud models", "Green has already answered in a paper on this server. A dashed box means this server has no key for that provider.", table(prov.profiles.cloud || {}))}
  ${card("On your own computer", "With Ollama. Private and free, but small models write weaker papers.", table(prov.profiles.local || {}))}
  ${card("Where a model can come from", "Any of these eight works in the config file. Key values are never shown. A paid OpenRouter model is refused by the code.", `<div class="flush scroll"><table class="stack"><thead><tr><th>Provider</th><th>Setting</th><th>On this server</th></tr></thead><tbody>${prov.providers.map(p => { const [n, url] = PROVIDER_INFO[p.name] || [p.name, "#"], ok = ready.has(p.name); return `<tr><td><a href="${url}" target="_blank" rel="noopener">${esc(n)}</a></td><td class="mono">${esc(p.key_env || "no key needed")}</td><td><span class="tag ${ok ? "good" : ""}">${ok ? (p.key_env ? "Key set" : "Running") : (p.key_env ? "No key" : "Not running")}</span></td></tr>`; }).join("")}</tbody></table></div>`)}`;
  labelCells(view());
}

/* ------------------------------------------------------------------ how it works */
const STEPS = [
  ["list", "Outline", "Reads your idea and results. Decides the title, the figures, what to search for, and what each section must say.", "You can stop here and change the plan."],
  ["image", "Plotting", "Decides which figures the paper needs and describes each one. Diagrams are drawn in draw.io, charts by tested code. A vision model looks at the picture and asks for changes.", "Charts can use only numbers from your log."],
  ["book", "Literature", "Searches four public indexes, grades every paper by how close it is to your work, reads the closest ones in full, and notes how yours differs.", "A paper that cannot be found is never cited."],
  ["pen", "Writing", "Writes one section at a time, and each one sees the sections before it. Then an editor reads the whole draft and fixes contradictions and wrong claims about sources.", "Plain code refuses any edit that adds a new number or source."],
  ["star", "Review", "A reviewer from a different model family scores the paper in five areas. The weak sections are revised and scored again.", "A new version is kept only if it scores at least as well."],
];
async function viewAbout() {
  const tick = t => `<li>${icon("check")}<span>${t}</span></li>`;
  view().innerHTML = `${head("How it works", "Five agents share one job, and plain code checks their work at every step. The design follows PaperOrchestra, a research system from Google, rebuilt here with free and open tools.")}
  <ol class="steps">${STEPS.map(([i, n, d, g]) => `<li class="card">${tile(i)}<h2>${n}</h2><p>${d}</p><p class="rule">${g}</p></li>`).join("")}</ol>
  <div class="grid g2">${card("What keeps it honest", "", `<ul class="checks">${["Made-up sources are removed before the paper is built.", "Every number about your work is compared with your log.", "Orders hidden in other papers are taken out, and the rest is marked as information only. The Results page shows how well that works.", "If the reviewer model changes in the middle, the older version is scored again, so the comparison stays fair.", "Paid models are refused by the code."].map(tick).join("")}</ul>`)}
    ${card("Use it from other apps", "", `<p>The same agents are available as seven MCP tools, so an AI assistant that supports MCP can search for sources, check a citation, draw a figure, check a paper or start a new one.</p><p style="margin-top:12px">There is also a REST API.</p><p style="margin-top:14px"><a class="btn" href="${API}/docs" target="_blank" rel="noopener">Open the API pages</a></p>`)}</div>
  ${card("The workflow", "LangGraph draws this picture from the running code, so it cannot go out of date.", `<div id="graph">Loading…</div>`)}`;
  const { mermaid } = await api("/api/graph");
  try {
    const m = (await import("https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs")).default;
    m.initialize({ startOnLoad: false, theme: isDark() ? "dark" : "neutral" });
    const { svg } = await m.render("g" + Date.now(), mermaid.replace("graph TD", "graph LR"));
    if ($("#graph")) $("#graph").innerHTML = svg;
  } catch { if ($("#graph")) $("#graph").innerHTML = `<pre>${esc(mermaid)}</pre>`; }
}

/* ------------------------------------------------------------------ header */
const isDark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
const themeLabel = () => { $("#theme").textContent = isDark() ? "Light mode" : "Dark mode"; $("#theme").setAttribute("aria-label", `Switch to ${isDark() ? "light" : "dark"} colours`); };
$("#theme").onclick = () => {
  const next = isDark() ? "light" : "dark";
  document.documentElement.dataset.theme = next; localStorage.setItem("theme", next); themeLabel();
  if (location.hash.startsWith("#/about")) route();
};
async function health() {
  const set = (cls, text) => { $("#health").className = cls; $("#health").innerHTML = `<i></i>${text}`; };
  try { const h = await api("/api/health"); set("on", "Server online"); $("#live").hidden = !h.jobs_running; $("#live").textContent = h.jobs_running; $("#live").title = "being written now"; }
  catch { set("off", "Server offline"); }
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", themeLabel);
themeLabel(); health(); setInterval(health, 15000);
route();
