/* Open PaperOrchestra dashboard: single-page app, hash routing, no build step. */
const $ = (sel, root = document) => root.querySelector(sel);
const view = () => document.getElementById("view");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 0) => Charts.fmt(v, d);
const pill = s => `<span class="pill ${esc(s)}">${esc(String(s || "").replace("_", " "))}</span>`;
let activeStream = null, activeTimer = null;

const API = (window.API_BASE || "").replace(/\/+$/, "");
async function api(path, opts = {}) {
  const r = await fetch(API + path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : r.statusText);
  return body;
}

/* ------------------------------------------------------------------ router */
const routes = { new: viewNew, runs: viewRuns, run: viewRun, job: viewJob, metrics: viewMetrics, models: viewModels, about: viewAbout };
function route() {
  if (activeStream) { activeStream.close(); activeStream = null; }
  if (activeTimer) { clearInterval(activeTimer); activeTimer = null; }
  const [name, arg, sub] = (location.hash.replace(/^#\//, "") || "runs").split("/");
  document.querySelectorAll("[data-nav]").forEach(a => a.classList.toggle("active", a.dataset.nav === name || (name === "run" && a.dataset.nav === "runs")));
  (routes[name] || viewRuns)(arg ? decodeURIComponent(arg) : undefined, sub);
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);

/* ------------------------------------------------------------------ new */
const KEY_FIELDS = [
  ["GEMINI_API_KEY", "Google AI Studio (Gemini)", "https://aistudio.google.com/apikey"],
  ["NVIDIA_API_KEY", "NVIDIA NIM", "https://build.nvidia.com"],
  ["OPENROUTER_API_KEY", "OpenRouter", "https://openrouter.ai/keys"],
  ["GROQ_API_KEY", "Groq", "https://console.groq.com/keys"],
];

async function viewNew() {
  view().innerHTML = `
  <h1>Write a new paper</h1>
  <p class="lead">Give the agents your idea and your experiment results. They plan the paper, find and verify real citations, draw figures, write every section, then review and revise it.</p>
  <div class="grid g2" style="grid-template-columns: 1.6fr 1fr">
    <div class="card">
      <div class="row" style="justify-content:space-between"><h2 style="margin:0">Your research material</h2>
        <button id="loadDemo">Load demo example</button></div>
      <label for="idea">Idea <span class="hint">(problem, method, contributions)</span></label>
      <textarea id="idea" placeholder="# Idea&#10;Problem: …&#10;Method: …"></textarea>
      <label for="log">Experimental log <span class="hint">(setup, baselines, result tables; numbers are copied exactly)</span></label>
      <textarea id="log" style="min-height:220px" placeholder="| Method | Accuracy |&#10;|---|---|"></textarea>
      <label for="guide">Venue guidelines <span class="hint">(optional)</span></label>
      <textarea id="guide" style="min-height:70px" placeholder="ICLR, 8 pages main text"></textarea>
    </div>
    <div class="grid" style="align-content:start">
      <div class="card">
        <h2>Models</h2>
        <div class="seg" id="profile"><button data-v="cloud" class="on">Free cloud APIs</button><button data-v="local">Local (Ollama)</button></div>
        <p class="muted" id="profileNote" style="font-size:12px;margin:8px 0 0"></p>
        <div id="keys"></div>
      </div>
      <div class="card">
        <h2>Options</h2>
        <div class="grid g2">
          <div><label for="figs">Figures</label><input id="figs" type="number" min="0" max="6" value="2"></div>
          <div><label for="iters">Refinement rounds</label><input id="iters" type="number" min="0" max="5" value="2"></div>
          <div><label for="cites">Max citations</label><input id="cites" type="number" min="5" max="60" value="25"></div>
          <div><label for="revs">Reviewers</label><input id="revs" type="number" min="1" max="3" value="1"></div>
        </div>
        <label class="check"><input type="checkbox" id="approve" checked> Pause after the outline so I can approve or edit it</label>
        <button class="primary" id="go" style="width:100%">Start the agents</button>
        <div id="err"></div>
      </div>
    </div>
  </div>`;
  let profile = "cloud", prov = null;
  try { prov = await api("/api/providers"); } catch { }
  const renderKeys = () => {
    const serverKeys = new Set((prov?.providers || []).filter(p => p.server_key).map(p => p.key_env));
    const ollama = (prov?.providers || []).find(p => p.name === "ollama");
    $("#profileNote").textContent = profile === "local"
      ? (ollama?.reachable ? "Ollama is reachable on the server." : "Ollama is not reachable from this server. Local mode works when you run the app on your own machine.")
      : "Each agent has a fallback chain of free models. One key is enough; more keys mean fewer rate-limit stalls.";
    $("#keys").innerHTML = profile === "local" ? "" : KEY_FIELDS.map(([env, name, url]) => `
      <label for="k_${env}">${name} <span class="hint">· <a href="${url}" target="_blank" rel="noopener">get a free key</a>${serverKeys.has(env) ? " · server has one" : ""}</span></label>
      <input id="k_${env}" type="password" autocomplete="off" placeholder="${serverKeys.has(env) ? "optional (server key is used)" : "paste key (optional)"}">`).join("") +
      `<p class="notice" style="margin-top:12px">Keys are sent only with this job, kept in server memory while it runs, and never written to disk or logs.</p>`;
  };
  renderKeys();
  $("#profile").addEventListener("click", e => {
    if (!e.target.dataset.v) return;
    profile = e.target.dataset.v;
    $("#profile").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === profile));
    renderKeys();
  });
  $("#loadDemo").onclick = async () => {
    const ex = await api("/api/example");
    $("#idea").value = ex.idea; $("#log").value = ex.experimental_log; $("#guide").value = ex.guidelines;
  };
  $("#go").onclick = async () => {
    const api_keys = {};
    KEY_FIELDS.forEach(([env]) => { const v = $("#k_" + env)?.value.trim(); if (v) api_keys[env] = v; });
    const body = {
      idea: $("#idea").value, experimental_log: $("#log").value, guidelines: $("#guide").value, profile, api_keys,
      max_figures: +$("#figs").value, refine_iterations: +$("#iters").value, max_citations: +$("#cites").value,
      n_reviewers: +$("#revs").value, approve_outline: $("#approve").checked,
    };
    $("#go").disabled = true; $("#err").innerHTML = "";
    try {
      const job = await api("/api/jobs", { method: "POST", body: JSON.stringify(body) });
      location.hash = "#/job/" + job.id;
    } catch (e) {
      $("#err").innerHTML = `<div class="error">${esc(e.message)}</div>`;
      $("#go").disabled = false;
    }
  };
}

/* ------------------------------------------------------------------ live job */
const STAGES = [
  ["outline", "1", "Outline", "plan, figure plan, search plan"],
  ["approve_outline", "", "Your approval", "human in the loop"],
  ["plotting", "2", "Plotting", "spec → matplotlib → critic"],
  ["literature", "3", "Literature", "search → verify → BibTeX"],
  ["writing", "4", "Section writing", "draft + LaTeX compile"],
  ["review_initial", "5", "Review", "simulated peer review"],
  ["refine", "5", "Refine", "revise weak sections"],
  ["review_candidate", "5", "Re-review", "accept or revert"],
  ["finalize", "", "Final PDF", "paper_final.pdf"],
];

function nodeHtml([id, n, t, s]) {
  return `<div class="node" id="node_${id}"><div class="n">${n ? "Agent " + n : "&nbsp;"}</div><div class="t">${t}</div><div class="s" id="ns_${id}">${s}</div></div>`;
}

async function viewJob(jid) {
  const S = Object.fromEntries(STAGES.map(s => [s[0], s]));
  view().innerHTML = `
  <div class="row" style="justify-content:space-between"><div><h1 id="jtitle">Running…</h1><p class="lead" style="margin:0">Job ${esc(jid)} · <span id="jstatus"></span></p></div>
    <a id="openRun" href="#/run/${encodeURIComponent(jid)}" style="display:none"><button class="primary">Open the paper</button></a></div>
  <div class="card" style="margin-top:18px">
    <div class="pipeline">
      ${nodeHtml(S.outline)}${nodeHtml(S.approve_outline)}
      <div class="node stack">${nodeHtml(S.plotting)}${nodeHtml(S.literature)}</div>
      ${nodeHtml(S.writing)}
      <div class="node stack">${nodeHtml(S.review_initial)}${nodeHtml(S.refine)}</div>
      <div class="node stack">${nodeHtml(S.review_candidate)}${nodeHtml(S.finalize)}</div>
    </div>
  </div>
  <div id="approval"></div>
  <div class="grid g4" style="margin-top:16px">
    <div class="card tile"><div class="label">Elapsed</div><div class="value" id="t_el">0:00</div></div>
    <div class="card tile"><div class="label">LLM calls</div><div class="value" id="t_calls">0</div><div class="note" id="t_fail"></div></div>
    <div class="card tile"><div class="label">Tokens</div><div class="value" id="t_tok">0</div><div class="note">prompt + completion</div></div>
    <div class="card tile"><div class="label">Reviewer score</div><div class="value" id="t_score">–</div><div class="note" id="t_hist"></div></div>
  </div>
  <div class="grid g2" style="margin-top:16px">
    <div class="card"><h2>Agent log</h2><div class="log" id="log"></div></div>
    <div class="card"><h2>Tokens by agent</h2><div class="chart" id="c_tok"></div></div>
  </div>`;
  let calls = 0, fails = 0, tokens = 0, t0 = Date.now(), done = false;
  const perAgent = {}, scores = [];
  const showElapsed = s => $("#t_el") && ($("#t_el").textContent = `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`);
  activeTimer = setInterval(() => { if (!done) showElapsed((Date.now() - t0) / 1000); }, 1000);
  const setNode = (id, cls, note) => {
    const n = $("#node_" + id); if (!n) return;
    n.classList.remove("running", "done", "error"); if (cls) n.classList.add(cls);
    if (note) $("#ns_" + id).textContent = note;
  };
  const logLine = (t, msg) => {
    const box = $("#log"); if (!box) return;
    const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 20;
    box.insertAdjacentHTML("beforeend", `<div><span class="ts">${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}</span> ${esc(msg)}</div>`);
    if (stick) box.scrollTop = box.scrollHeight;
  };
  let chartTimer = null;
  const drawTokens = () => {
    clearTimeout(chartTimer);
    chartTimer = setTimeout(() => $("#c_tok") && Charts.hbar($("#c_tok"), Object.entries(perAgent).map(([k, v]) => ({ label: k, value: v })), { title: "tokens by agent" }), 300);
  };
  const job = await api("/api/jobs/" + jid).catch(() => null);
  if (!job) { view().innerHTML = `<h1>Job not found</h1><p class="lead">It may have finished before the server restarted. <a href="#/runs/">See all runs</a>.</p>`; return; }
  $("#jstatus").innerHTML = pill(job.status);
  if (job.title) $("#jtitle").textContent = job.title;
  t0 = Date.now() - (job.elapsed || 0) * 1000;  // server-side clock, so reopening the page keeps the right time
  showElapsed(job.elapsed || 0);

  const es = new EventSource(`${API}/api/jobs/${jid}/events`);
  activeStream = es;
  es.onmessage = m => {
    const ev = JSON.parse(m.data);
    switch (ev.type) {
      case "stage_start": setNode(ev.stage, "running"); break;
      case "stage_end":
        if (ev.status === "paused") break;  // waiting for approval, shown by the status event
        setNode(ev.stage, ev.status === "error" ? "error" : "done", `${fmt(ev.seconds, 0)} s`); break;
      case "log": logLine(ev.t || 0, ev.message); break;
      case "outline": $("#jtitle").textContent = ev.title || "Untitled"; break;
      case "llm_call":
        calls++; if (!ev.ok) fails++;
        tokens += (ev.prompt_tokens || 0) + (ev.completion_tokens || 0);
        perAgent[ev.role] = (perAgent[ev.role] || 0) + (ev.prompt_tokens || 0) + (ev.completion_tokens || 0);
        $("#t_calls").textContent = fmt(calls); $("#t_fail").textContent = fails ? `${fails} failed or retried` : "";
        $("#t_tok").textContent = fmt(tokens); drawTokens(); break;
      case "review":
        scores.push(ev.overall); $("#t_score").textContent = fmt(ev.overall, 1);
        $("#t_hist").textContent = "history: " + scores.map(s => fmt(s, 1)).join(" → "); break;
      case "decision": logLine(ev.t || 0, `Revision ${ev.version} ${ev.accepted ? "accepted" : "rejected, reverted"}`); break;
      case "status":
        $("#jstatus").innerHTML = pill(ev.status);
        if (ev.status === "awaiting_approval") { setNode("approve_outline", "running", "waiting for you"); showApproval(jid); }
        if (ev.status === "running") $("#approval").innerHTML = "";
        if (ev.status === "done") { $("#openRun").style.display = ""; }
        if (ev.status === "error") { $("#approval").innerHTML = `<div class="error">${esc(ev.error || "The run failed.")}</div>`; }
        break;
      case "awaiting_approval": setNode("approve_outline", "running", "waiting for you"); break;
    }
  };
  es.addEventListener("end", async () => {
    done = true; es.close();
    const j = await api("/api/jobs/" + jid).catch(() => null);
    if (j) showElapsed(j.elapsed);
  });
}

async function showApproval(jid) {
  const job = await api("/api/jobs/" + jid);
  const o = job.pending_outline; if (!o) return;
  $("#approval").innerHTML = `
  <div class="card" style="margin-top:16px;border-color:var(--warning)">
    <h2>Approve the outline</h2>
    <p class="muted" style="margin-top:-6px">The agents are paused. Edit the title or the full plan (JSON), then continue.</p>
    <label for="ap_title">Title</label><input id="ap_title" type="text" value="${esc(o.title)}">
    <div class="grid g2">
      <div><h3 style="margin-top:14px">Figures planned</h3><ul>${(o.visualization_plan || []).map(f => `<li><b>${esc(f.id)}</b> (${esc(f.kind)}): ${esc(f.description)}</li>`).join("") || "<li>none</li>"}</ul></div>
      <div><h3 style="margin-top:14px">Sections</h3><ul>${Object.entries(o.sections || {}).map(([k, v]) => `<li><b>${esc(k)}</b>: ${(v.bullets || []).length} points</li>`).join("")}</ul></div>
    </div>
    <details><summary>Edit full plan (JSON)</summary><textarea id="ap_json" class="mono" style="min-height:260px">${esc(JSON.stringify(o, null, 2))}</textarea></details>
    <div class="row" style="margin-top:12px"><button class="primary" id="ap_go">Approve and continue</button><span id="ap_err"></span></div>
  </div>`;
  $("#ap_go").onclick = async () => {
    let outline;
    try { outline = JSON.parse($("#ap_json").value); } catch { $("#ap_err").innerHTML = `<span class="error">The JSON is not valid.</span>`; return; }
    outline.title = $("#ap_title").value.trim() || outline.title;
    await api(`/api/jobs/${jid}/approve`, { method: "POST", body: JSON.stringify({ outline }) });
  };
}

/* ------------------------------------------------------------------ runs */
async function viewRuns() {
  view().innerHTML = `<h1>Runs</h1><p class="lead">Every paper the agents have written. The two sample runs use the same demo idea: one on a local 7B model (Ollama), one on the free cloud models.</p><div class="card" id="tbl">Loading…</div>`;
  const runs = await api("/api/runs");
  $("#tbl").innerHTML = runs.length ? `<table><thead><tr><th>Title</th><th>Status</th><th>Created</th><th class="num">Score</th><th class="num">Citations</th><th class="num">Minutes</th><th class="num">Tokens</th></tr></thead><tbody>
    ${runs.map(r => `<tr class="click" data-id="${esc(r.id)}"><td><b>${esc(r.title)}</b>${r.sample ? ` <span class="pill">${esc(r.sample_label || "sample")}</span>` : ""}</td><td>${pill(r.status)}</td><td class="muted">${esc(r.created)}</td>
    <td class="num">${r.score != null ? fmt(r.score, 1) + "/10" : "–"}</td><td class="num">${fmt(r.citations)}</td><td class="num">${fmt(r.minutes, 1)}</td><td class="num">${r.tokens ? fmt(r.tokens) : "–"}</td></tr>`).join("")}
  </tbody></table>` : `<p>No runs yet. <a href="#/new">Write your first paper</a>.</p>`;
  $("#tbl").querySelectorAll("tr.click").forEach(tr => tr.onclick = () => {
    const r = runs.find(x => x.id === tr.dataset.id);
    location.hash = (r.status === "running" || r.status === "awaiting_approval" || r.status === "queued" ? "#/job/" : "#/run/") + encodeURIComponent(r.id);
  });
}

async function viewRun(rid, tab) {
  view().innerHTML = "<p>Loading…</p>";
  let data;
  try { data = await api("/api/runs/" + encodeURIComponent(rid)); } catch (e) { view().innerHTML = `<div class="error">${esc(e.message)}</div>`; return; }
  const { card, metrics, files, outline, citations } = data;
  const q = metrics.quality || {}, t = metrics.telemetry || {}, c = q.citations || {}, r = q.review || {}, doc = q.document || {};
  const fileUrl = f => `${API}/api/runs/${encodeURIComponent(rid)}/files/${f.split("/").map(encodeURIComponent).join("/")}`;
  const pdf = files.includes("paper_final.pdf") ? "paper_final.pdf" : files.filter(f => /^paper_v\d+\.pdf$/.test(f)).pop();
  view().innerHTML = `
  <div class="row" style="justify-content:space-between;align-items:flex-start"><div><h1>${esc(card.title)}</h1>
    <p class="lead" style="margin:0">${pill(card.status)} · ${esc(card.created)} ${usedModels(metrics).length ? "· models: " + esc(usedModels(metrics).join(", ")) : ""}</p></div>
    ${pdf ? `<a href="${fileUrl(pdf)}" target="_blank"><button class="primary">Download PDF</button></a>` : ""}</div>
  <div class="grid g4" style="margin-top:18px">
    <div class="card tile"><div class="label">Reviewer score (final)</div><div class="value">${r.final != null ? fmt(r.final, 1) : "–"}<span class="muted" style="font-size:14px"> / 10</span></div><div class="note">${(r.history || []).map(s => fmt(s, 1)).join(" → ")} over ${r.iterations ?? 0} refinement round(s)</div></div>
    <div class="card tile"><div class="label">Verified citations</div><div class="value">${fmt(c.in_bibliography)}</div><div class="note">${fmt(c.cited_in_paper)} cited in text (${fmt((c.citation_coverage || 0) * 100)}%)</div></div>
    <div class="card tile"><div class="label">Citation precision</div><div class="value">${c.citation_precision != null ? fmt(c.citation_precision * 100) + "%" : "–"}</div><div class="note">${fmt(c.hallucinated_keys_removed)} made-up keys caught and removed</div></div>
    <div class="card tile"><div class="label">Paper</div><div class="value">${doc.pages ? fmt(doc.pages) + " pages" : (doc.pdf_compiled ? "PDF" : "no PDF")}</div><div class="note">${fmt(doc.words)} words · ${fmt(q.figures?.count)} figures · ${fmt(doc.tables)} tables</div></div>
  </div>
  <div class="tabs" id="tabs">${["Paper", "Metrics", "Figures", "Citations", "Outline", "Files"].map((n, i) => `<button data-t="${n}" class="${i ? "" : "on"}">${n}</button>`).join("")}</div>
  <div id="tab"></div>`;

  const tabs = {
    Paper: () => pdf ? `<iframe class="pdf" src="${fileUrl(pdf)}" title="paper PDF"></iframe>` : `<p class="muted">No PDF was produced for this run.</p>`,
    Metrics: () => `
      <div class="grid g2">
        <div class="card"><h2>Reviewer scores by axis</h2><div class="sub">1–5 per axis, first draft vs the version kept as the final paper</div><div class="chart" id="c_axes"></div></div>
        <div class="card"><h2>Overall score per version</h2><div class="sub">a revision is kept only if the score does not drop; a lower one is rejected and the loop stops</div><div class="chart" id="c_hist"></div></div>
        <div class="card"><h2>Citation funnel</h2><div class="sub">search results → verified → bibliography → cited</div><div class="chart" id="c_fun"></div></div>
        ${q.rag?.enabled ? `<div class="card"><h2>Retrieval (RAG)</h2><div class="sub">passages from cited papers given to the writer</div><table><tbody>
          <tr><td>Search mode</td><td class="num">${esc(q.rag.mode === "hybrid" ? "BM25 + embeddings" : "BM25 keywords")}</td></tr>
          <tr><td>Papers indexed / with full text</td><td class="num">${fmt(q.rag.papers_indexed)} / ${fmt(q.rag.papers_fulltext)}</td></tr>
          <tr><td>Chunks in the index</td><td class="num">${fmt(q.rag.chunks)}</td></tr>
          <tr><td>Retrieval queries</td><td class="num">${fmt(q.rag.queries)}</td></tr>
          <tr><td>Different papers retrieved</td><td class="num">${fmt(q.rag.papers_retrieved)}</td></tr>
        </tbody></table></div>` : ""}
        ${t.per_agent && !t.partial ? `<div class="card"><h2>Models used</h2><div class="sub">the model in each agent's chain that answered${t.fallbacks ? `; ${fmt(t.fallbacks)} call(s) fell back to a later model` : ""}</div><table><thead><tr><th>Agent</th><th>Model</th><th class="num">Calls</th><th class="num">Failed</th><th class="num">Mean s</th></tr></thead><tbody>
          ${Object.entries(t.per_agent).map(([k, v]) => `<tr><td>${esc(k)}</td><td style="font-size:12px">${esc((v.models || []).join(", ") || "–")}</td><td class="num">${fmt(v.calls)}</td><td class="num">${fmt(v.failed)}</td><td class="num">${fmt(v.latency_mean, 1)}</td></tr>`).join("")}
        </tbody></table></div>` : ""}
        <div class="card"><h2>LLM calls by agent</h2><div class="sub">${t.partial ? "older run: only call counts were recorded" : "all calls, including retries"}</div><div class="chart" id="c_calls"></div></div>
        ${t.per_agent && !t.partial ? `
        <div class="card"><h2>Tokens by agent</h2><div class="sub">prompt + completion${t.tokens_estimated ? " (some estimated from length)" : ""}</div><div class="chart" id="c_tok"></div></div>
        <div class="card"><h2>Mean latency by agent</h2><div class="sub">seconds per successful call</div><div class="chart" id="c_lat"></div></div>
        <div class="card"><h2>Time per stage</h2><div class="sub">seconds; plotting and literature run in parallel</div><div class="chart" id="c_stage"></div></div>
        <div class="card"><h2>Run telemetry</h2><table><tbody>
          <tr><td>Wall time</td><td class="num">${fmt((t.wall_seconds || 0) / 60, 1)} min</td></tr>
          <tr><td>LLM calls / failures</td><td class="num">${fmt(t.llm_calls)} / ${fmt(t.llm_failures)}</td></tr>
          <tr><td>Fallbacks to a backup model</td><td class="num">${fmt(t.fallbacks)}</td></tr>
          <tr><td>Latency p50 / p95</td><td class="num">${fmt(t.latency_p50, 1)} s / ${fmt(t.latency_p95, 1)} s</td></tr>
          <tr><td>LaTeX compiles / failures / LLM fixes</td><td class="num">${fmt(t.counters?.latex_compiles)} / ${fmt(t.counters?.latex_failures)} / ${fmt(t.counters?.latex_llm_fixes)}</td></tr>
        </tbody></table></div>` : ""}
      </div>`,
    Figures: () => `<div class="figs">${files.filter(f => f.startsWith("figures/") && f.endsWith(".png")).map(f => `<figure style="margin:0"><img src="${fileUrl(f)}" alt="${esc(f)}"><figcaption class="muted" style="font-size:12px">${esc(f)}</figcaption></figure>`).join("") || "<p class='muted'>No figures.</p>"}</div>`,
    Citations: () => `<div class="card"><table><thead><tr><th>Key</th><th>Title</th><th class="num">Year</th><th>Source</th><th class="num">Cited by</th></tr></thead><tbody>
      ${citations.map(p => `<tr><td><code>${esc(p.bibkey)}</code></td><td>${p.doi ? `<a href="https://doi.org/${esc(p.doi)}" target="_blank" rel="noopener">${esc(p.title)}</a>` : esc(p.title)}</td><td class="num">${esc(p.year)}</td><td>${esc(p.source)}</td><td class="num">${fmt(p.citations)}</td></tr>`).join("")}</tbody></table></div>`,
    Outline: () => `<div class="card"><pre class="mermaid-src" style="max-height:600px">${esc(JSON.stringify(outline, null, 2))}</pre></div>`,
    Files: () => `<div class="card files">${files.map(f => `<a href="${fileUrl(f)}" target="_blank">${esc(f)}</a>`).join("")}</div>`,
  };
  const draw = name => {
    $("#tab").innerHTML = tabs[name]();
    if (name !== "Metrics") return;
    const versions = r.versions || [];
    if (versions.length) {
      const first = versions[0];
      const kept = versions.find(v => v.version === r.kept_version) || versions[versions.length - 1];
      const axes = Object.keys(first.scores || {});
      const series = [{ name: "first draft (" + first.version + ")", values: axes.map(a => first.scores[a]) }];
      if (kept !== first) series.push({ name: "final paper (" + kept.version + ")", values: axes.map(a => kept.scores[a]) });
      Charts.grouped($("#c_axes"), axes.map(a => a.replace("_", " ")), series, { max: 5, ticks: 5, decimals: 1 });
      Charts.line($("#c_hist"), (r.history || []).map((v, i) => ({ label: "v" + i, value: v })), { max: 10, decimals: 1 });
    } else { $("#c_axes").innerHTML = $("#c_hist").innerHTML = "<p class='muted'>No reviews yet.</p>"; }
    const stages = [["search results", c.candidates_found], ["verified (deduped)", c.verified_candidates], ["in bibliography", c.in_bibliography], ["cited in the paper", c.cited_in_paper]].filter(s => s[1] != null);
    Charts.funnel($("#c_fun"), stages.map(([label, value]) => ({ label, value })));
    const pa = t.per_agent || {};
    Charts.hbar($("#c_calls"), Object.entries(pa).map(([k, v]) => ({ label: k, value: v.calls })).sort((a, b) => b.value - a.value));
    if ($("#c_tok")) {
      Charts.hbar($("#c_tok"), Object.entries(pa).map(([k, v]) => ({ label: k, value: v.prompt_tokens + v.completion_tokens, tip: `${k}: <b>${fmt(v.prompt_tokens)}</b> prompt + <b>${fmt(v.completion_tokens)}</b> completion<br>${esc(v.models.join(", "))}` })).sort((a, b) => b.value - a.value));
      Charts.hbar($("#c_lat"), Object.entries(pa).map(([k, v]) => ({ label: k, value: v.latency_mean, tip: `${k}: mean <b>${fmt(v.latency_mean, 1)} s</b>, p95 <b>${fmt(v.latency_p95, 1)} s</b>` })).sort((a, b) => b.value - a.value), { decimals: 1, unit: " s" });
      const order = STAGES.map(s => s[0]);
      Charts.hbar($("#c_stage"), Object.entries(t.stages || {}).filter(([k]) => k !== "approve_outline").sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0])).map(([k, v]) => ({ label: k.replace("_", " "), value: v.seconds })), { unit: " s", left: 120 });
    }
  };
  $("#tabs").onclick = e => {
    if (!e.target.dataset.t) return;
    $("#tabs").querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.target));
    draw(e.target.dataset.t);
  };
  // #/run/<id>/metrics opens a tab directly (handy for sharing a link)
  const start = ["Paper", "Metrics", "Figures", "Citations", "Outline", "Files"].find(n => n.toLowerCase() === (tab || "").toLowerCase()) || "Paper";
  $("#tabs").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.t === start));
  draw(start);
}

/* ------------------------------------------------------------------ metrics */
async function viewMetrics() {
  view().innerHTML = `<h1>Metrics</h1><p class="lead">Quality and cost across every finished run, plus the latest offline evaluation.</p><div id="m">Loading…</div>`;
  const o = await api("/api/metrics/overview");
  const a = o.averages || {};
  const ev = o.eval;
  $("#m").innerHTML = `
  <div class="grid g4">
    <div class="card tile"><div class="label">Finished runs</div><div class="value">${fmt(o.count)}</div></div>
    <div class="card tile"><div class="label">Mean reviewer score</div><div class="value">${a.score_final != null ? fmt(a.score_final, 1) : "–"}<span class="muted" style="font-size:14px"> / 10</span></div><div class="note">mean gain from refinement ${a.gain != null ? (a.gain >= 0 ? "+" : "") + fmt(a.gain, 2) : "–"}; only compare runs judged by the same reviewer model</div></div>
    <div class="card tile"><div class="label">Citation precision</div><div class="value">${a.precision != null ? fmt(a.precision * 100) + "%" : "–"}</div><div class="note">share of model-written citation keys that were real</div></div>
    <div class="card tile"><div class="label">PDF compile rate</div><div class="value">${o.compile_rate != null ? fmt(o.compile_rate * 100) + "%" : "–"}</div><div class="note">after automatic LaTeX repair</div></div>
  </div>
  <div class="grid g2" style="margin-top:16px">
    <div class="card"><h2>Final score by run</h2><div class="chart" id="c_runs"></div></div>
    <div class="card"><h2>Verified citations by run</h2><div class="chart" id="c_cit"></div></div>
  </div>
  <div class="card" style="margin-top:16px"><h2>All runs</h2><table><thead><tr><th>Run</th><th class="num">Score v0 → final</th><th class="num">Citations (cited)</th><th class="num">Precision</th><th class="num">Pages</th><th class="num">Minutes</th><th class="num">LLM calls</th><th>Models</th></tr></thead><tbody>
    ${o.runs.map(r => `<tr class="click" data-id="${esc(r.id)}"><td>${esc(r.title || r.id)}${r.label ? ` <span class="pill">${esc(r.label)}</span>` : ""}</td><td class="num">${fmt(r.score_initial, 1)} → ${fmt(r.score_final, 1)}</td><td class="num">${fmt(r.citations)} (${fmt(r.cited)})</td><td class="num">${r.precision != null ? fmt(r.precision * 100) + "%" : "–"}</td><td class="num">${fmt(r.pages)}</td><td class="num">${fmt(r.minutes, 1)}</td><td class="num">${fmt(r.llm_calls)}</td><td class="muted" style="font-size:12px">${esc((r.models || []).join(", ") || "–")}</td></tr>`).join("")}
  </tbody></table></div>
  ${ev ? `<div class="card" style="margin-top:16px"><h2>Offline evaluation · ${esc(ev.created || "")}</h2><div class="sub">${esc(ev.description || "")}</div>
    <table><thead><tr>${ev.columns.map(c => `<th class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("")}</tr></thead><tbody>
    ${ev.rows.map(row => `<tr>${ev.columns.map(c => `<td class="${c.num ? "num" : ""}">${esc(row[c.key] ?? "–")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` :
    `<p class="notice" style="margin-top:16px">No offline evaluation yet. Run <code>python -m eval.run_eval</code> to benchmark models and fill this table.</p>`}`;
  Charts.hbar($("#c_runs"), o.runs.map(r => ({ label: (r.label || r.title || r.id).slice(0, 18), value: r.score_final, tip: `${esc(r.title)}: <b>${fmt(r.score_final, 1)}</b>/10` })), { max: 10, decimals: 1, left: 140 });
  Charts.hbar($("#c_cit"), o.runs.map(r => ({ label: (r.label || r.title || r.id).slice(0, 18), value: r.citations, tip: `${esc(r.title)}: <b>${fmt(r.citations)}</b> verified, ${fmt(r.cited)} cited` })), { left: 140 });
  $("#m").querySelectorAll("tr.click").forEach(tr => tr.onclick = () => location.hash = "#/run/" + encodeURIComponent(tr.dataset.id));
}


/* models that answered at least one call in a run (falls back to the configured first choice) */
function usedModels(metrics) {
  const pa = metrics.telemetry?.per_agent || {};
  const used = [...new Set(Object.values(pa).flatMap(v => v.models || []))];
  if (used.length) return used;
  const first = Object.values(metrics.config?.models || {})[0]?.[0];
  return first ? [first] : [];
}

/* ------------------------------------------------------------------ models */
const PROVIDER_INFO = {
  nvidia: ["NVIDIA NIM", "https://build.nvidia.com"], gemini: ["Google AI Studio", "https://aistudio.google.com/apikey"],
  openrouter: ["OpenRouter", "https://openrouter.ai/keys"], groq: ["Groq", "https://console.groq.com/keys"],
  cerebras: ["Cerebras", "https://cloud.cerebras.ai"], mistral: ["Mistral", "https://console.mistral.ai"],
  ollama: ["Ollama (local)", "https://ollama.com"], lmstudio: ["LM Studio (local)", "https://lmstudio.ai"],
};
async function viewModels() {
  view().innerHTML = `<h1>Models</h1><p class="lead">Every agent has a chain of models. The first one that answers is used; if it fails or hits a rate limit, the next one takes over.</p><div id="mm">Loading…</div>`;
  const [prov, o] = await Promise.all([api("/api/providers"), api("/api/metrics/overview").catch(() => ({ runs: [] }))]);
  const ready = new Set(prov.providers.filter(p => p.server_key || p.reachable).map(p => p.name));
  const seen = new Set((o.runs || []).flatMap(r => r.models || []));
  const chip = spec => {
    const name = spec.split(":")[0];
    const cls = ready.has(name) ? "on" : "off";
    return `<span class="chip ${cls}" title="${ready.has(name) ? "server has a key for " + name : "no server key for " + name + " (a user can still paste one)"}">${esc(spec)}${seen.has(spec) ? ' <b title="answered in a saved run">✓</b>' : ""}</span>`;
  };
  const profileCard = (label, chains) => `<div class="card"><h2>${esc(label)}</h2><table><thead><tr><th>Agent</th><th>Chain (tried left to right)</th></tr></thead><tbody>
    ${Object.entries(chains).map(([role, chain]) => `<tr><td>${esc(role)}</td><td>${chain.map(chip).join(" → ")}</td></tr>`).join("")}</tbody></table></div>`;
  $("#mm").innerHTML = `
  <div class="card"><h2>Providers</h2><div class="sub">keys set on this server (values are never shown). Users can also paste their own key for one job on the New paper page.</div>
    <table><thead><tr><th>Provider</th><th>Key variable</th><th>Status</th></tr></thead><tbody>
    ${prov.providers.map(p => { const [n, url] = PROVIDER_INFO[p.name] || [p.name, ""]; return `<tr><td>${url ? `<a href="${url}" target="_blank" rel="noopener">${esc(n)}</a>` : esc(n)}</td><td><code>${esc(p.key_env || "none")}</code></td><td>${p.key_env ? (p.server_key ? pill("done").replace("done</span>", "key set</span>") : '<span class="muted">no key</span>') : (p.reachable ? pill("done").replace("done</span>", "reachable</span>") : '<span class="muted">not reachable</span>')}</td></tr>`; }).join("")}
    </tbody></table></div>
  <div class="grid" style="margin-top:16px">${Object.entries(prov.profiles).map(([k, v]) => profileCard(k === "cloud" ? "Free cloud profile (config.json)" : k === "local" ? "Local profile (config.local.json)" : k, v)).join("")}</div>
  <p class="notice" style="margin-top:16px">Green: the server has a key for that provider. ✓: the model answered in at least one saved run. Free model lists change often; run <code>python docs/check_models.py</code> to test every name before a demo.</p>`;
}

/* ------------------------------------------------------------------ about */
async function viewAbout() {
  view().innerHTML = `
  <h1>How it works</h1>
  <p class="lead">An open re-implementation of PaperOrchestra (Google Cloud AI Research) as a LangGraph workflow of five agents.</p>
  <div class="grid g2">
    <div class="card"><h2>The agent graph</h2><div class="sub">generated live from the LangGraph definition</div><div id="graph">Loading…</div></div>
    <div class="card"><h2>What each agent does</h2>
      <ol>
        <li><b>Outline</b>: turns your idea and log into a title, a figure plan, a literature search plan and a section plan.</li>
        <li><b>Plotting</b>: the model writes a JSON figure spec; built-in matplotlib renderers draw it; a vision model critiques it.</li>
        <li><b>Literature</b>: searches Semantic Scholar, OpenAlex and arXiv; keeps only papers whose title, abstract and date verify; writes BibTeX, the introduction and related work.</li>
        <li><b>Retrieval (RAG)</b>: downloads the full text of the top cited arXiv papers, splits it into chunks and indexes it (BM25, plus embeddings when a key is set). Writers and the refiner get the best passages, so claims about other work come from the papers themselves.</li>
        <li><b>Section writing</b>: method, experiments (tables from your log), conclusion and abstract, then compiles LaTeX and repairs errors.</li>
        <li><b>Content refinement</b>: a simulated reviewer scores five axes; weak sections are revised; a revision is kept only if the score does not drop.</li>
      </ol>
      <h3>Guardrails</h3>
      <ul>
        <li>Citation keys the model invents are removed before compiling.</li>
        <li>Numbers must come from your experimental log.</li>
        <li>Retrieved passages are marked as untrusted text, so instructions hidden in a paper are not followed.</li>
        <li>Each agent has a fallback chain of free models for rate limits.</li>
        <li>Optional human approval of the outline (LangGraph interrupt).</li>
      </ul>
    </div>
  </div>`;
  const { mermaid } = await api("/api/graph");
  const box = $("#graph");
  try {
    const m = (await import("https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs")).default;
    const dark = document.documentElement.dataset.theme === "dark" || (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
    m.initialize({ startOnLoad: false, theme: dark ? "dark" : "neutral" });
    const { svg } = await m.render("g" + Date.now(), mermaid);
    box.innerHTML = svg;
  } catch {
    box.innerHTML = `<pre class="mermaid-src">${esc(mermaid)}</pre>`;
  }
}

/* ------------------------------------------------------------------ chrome */
async function health() {
  try { const h = await api("/api/health"); $("#health").innerHTML = `${pill("done").replace("done</span>", "online</span>")} <span class="muted">${h.jobs_running} running</span>`; }
  catch { $("#health").innerHTML = pill("error").replace("error</span>", "offline</span>"); }
}
$("#theme").onclick = () => {
  const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.dataset.theme = cur === "dark" ? "light" : "dark";
  localStorage.setItem("theme", document.documentElement.dataset.theme);
  route();
};
if (localStorage.getItem("theme")) document.documentElement.dataset.theme = localStorage.getItem("theme");
health(); setInterval(health, 15000);
route();
