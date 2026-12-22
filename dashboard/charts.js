/* Small charts without a library: HTML bars, one SVG line, and the score (one staff per agent). */
(function () {
  const fmt = (v, d = 0) => (v == null || isNaN(v) ? "–" : Number(v).toLocaleString("en", { maximumFractionDigits: d }));
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* Tooltips: any element with data-tip, by mouse or keyboard. The text is always set as text, never as HTML. */
  const tip = () => document.getElementById("tip");
  function show(target, x, y) {
    const t = tip();
    t.textContent = target.dataset.tip;
    t.style.display = "block";
    t.style.left = Math.max(8, Math.min(x + 14, innerWidth - t.offsetWidth - 8)) + "px";
    t.style.top = Math.max(8, Math.min(y + 16, innerHeight - t.offsetHeight - 8)) + "px";
  }
  document.addEventListener("mousemove", e => {
    const el = e.target.closest?.("[data-tip]");
    if (el) show(el, e.clientX, e.clientY); else tip().style.display = "none";
  });
  document.addEventListener("focusin", e => {
    const el = e.target.closest?.("[data-tip]");
    if (el) { const r = el.getBoundingClientRect(); show(el, r.left, r.bottom); }
  });

  /* data: [{label, value, tip?}] */
  function hbar(box, data, { max, decimals = 0, unit = "" } = {}) {
    data = data.filter(d => d.value != null);
    if (!data.length) { box.innerHTML = '<p class="soft">Nothing recorded.</p>'; return; }
    const top = max || Math.max(...data.map(d => d.value)) || 1;
    box.innerHTML = `<div class="hb">${data.map(d => `<div class="lab">${esc(d.label)}</div>
      <div class="rail2" data-tip="${esc(d.tip || `${d.label}: ${fmt(d.value, decimals)}${unit}`)}"><div class="fill" style="width:${(d.value / top) * 78}%"></div><span class="val">${fmt(d.value, decimals)}${unit}</span></div>`).join("")}</div>`;
  }

  /* Two values per row, e.g. first draft against final paper. series: [{name, values}] */
  function pairs(box, labels, series, { max = 5, decimals = 1 } = {}) {
    box.innerHTML = (series.length > 1 ? `<div class="legend">${series.map((s, i) => `<span><i class="${i ? "" : "s2"}"></i>${esc(s.name)}</span>`).join("")}</div>` : "") +
      `<div class="hb pairs">${labels.map((l, i) => `<div class="lab">${esc(l)}</div><div class="rail2" data-tip="${esc(series.map(s => `${s.name}: ${fmt(s.values[i], decimals)} of ${max}`).join(", "))}">${series.map((s, k) =>
        `<div><div class="fill ${series.length > 1 && !k ? "second" : ""}" style="width:${((s.values[i] || 0) / max) * 82}%"></div><span class="val">${fmt(s.values[i], decimals)}</span></div>`).join("")}</div>`).join("")}</div>`;
  }

  /* Score of each version. points: [{label, value, kept}] Drawn at the real width, so the text keeps its size. */
  function line(box, points, { max = 10 } = {}) {
    if (!points.length) { box.innerHTML = '<p class="soft">Nothing recorded.</p>'; return; }
    const draw = () => {
      const W = box.clientWidth, H = 210, L = 28, B = 44, T = 26, R = 30;
      if (!W) return;
      const x = i => (points.length === 1 ? W / 2 : L + 24 + ((W - L - R - 48) * i) / (points.length - 1));
      const y = v => T + (H - T - B) * (1 - v / max);
      const grid = [0, max / 2, max].map(v => `<line x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L - 8}" y="${y(v) + 5}" text-anchor="end">${v}</text>`).join("");
      box.innerHTML = `<svg height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Score per version: ${esc(points.map(p => `${p.label} ${p.value}`).join(", "))}">${grid}
        <polyline points="${points.map((p, i) => `${x(i)},${y(p.value)}`).join(" ")}" fill="none" stroke="var(--c1)" stroke-width="2"/>
        ${points.map((p, i) => `<g data-tip="${esc(`${p.label}: ${fmt(p.value, 1)} of ${max}${p.note ? `, ${p.note}` : ""}`)}"><circle cx="${x(i)}" cy="${y(p.value)}" r="18" fill="transparent"/><circle cx="${x(i)}" cy="${y(p.value)}" r="6" fill="${p.note === "rejected" ? "var(--card)" : "var(--c1)"}" stroke="var(--c1)" stroke-width="2"/></g>
          <text class="val" x="${x(i)}" y="${y(p.value) - 14}" text-anchor="middle">${fmt(p.value, 1)}</text><text x="${x(i)}" y="${H - 22}" text-anchor="middle">${esc(p.label)}</text><text x="${x(i)}" y="${H - 5}" text-anchor="middle">${esc(p.note || "")}</text>`).join("")}</svg>`;
    };
    new ResizeObserver(draw).observe(box);
    draw();
  }

  /* ---- the score ---- */
  const STAVES = [
    ["outline", "Outline", "plans the paper"],
    ["plotting", "Plotting", "draws the figures"],
    ["literature", "Literature", "finds real papers"],
    ["writing", "Writing", "writes and checks"],
    ["review", "Review", "scores and revises"],
  ];
  const ROW = { outline: "outline", approve_outline: "outline", plotting: "plotting", literature: "literature", writing: "writing", review_initial: "review", refine: "review", review_candidate: "review", finalize: "review" };
  const NAME = { outline: "Plan", approve_outline: "Your turn", plotting: "Figures", literature: "Research", writing: "Draft", review_initial: "Review", refine: "Revise", review_candidate: "Review", finalize: "Final PDF" };
  const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

  /* The writer model also writes captions and the introduction, so its early calls belong to those stages. */
  function rowOf(call, spans) {
    const writing = spans.find(s => s.stage === "writing"), review = spans.find(s => s.stage === "review_initial");
    if (call.role === "outline") return !spans.some(s => s.stage === "literature" && call.t >= s.start) ? "outline" : "literature";
    if (call.role === "plot" || call.role === "vision") return "plotting";
    if (call.role === "literature") return "literature";
    if (call.role === "reviewer" || call.role === "refiner") return "review";
    if (call.role === "editor") return review && call.t >= review.start ? "review" : "writing";
    return writing && call.t >= writing.start ? "writing" : "literature";
  }

  /* spans: [{stage, start, seconds, live?, status?}], calls: [{t, role, s, ok}], total: seconds shown */
  function score(box, { spans, calls = [], total }) {
    const end = Math.max(total || 0, ...spans.map(s => s.start + s.seconds), 1);
    const step = [30, 60, 120, 300, 600, 1200, 1800, 3600].find(s => end / s <= 6) || 7200;
    const ticks = [];
    for (let t = 0; t < end - step * .45; t += step) ticks.push(t);
    ticks.push(end);
    box.innerHTML = `<div class="score">${STAVES.map(([id, name, what]) => `<div class="staff"><div class="staff-name">${name}<small>${what}</small></div><div class="track">
      ${spans.filter(s => ROW[s.stage] === id && (s.stage !== "approve_outline" || s.seconds > 3 || s.live)).map(s => {
        const w = (s.seconds / end) * 100;
        const cls = [s.stage === "refine" ? "refine" : "", s.stage === "approve_outline" ? "wait" : "", s.live ? "live" : "", s.status === "error" ? "err" : "", w < 7 ? "narrow" : ""].join(" ");
        return `<div class="bar ${cls}" style="left:${Math.min(99.4, (s.start / end) * 100)}%;width:${w}%" data-tip="${NAME[s.stage]}: ${clock(s.start)} to ${clock(s.start + s.seconds)} (${fmt(s.seconds)} s)">${w < 7 ? "" : NAME[s.stage]}</div>`;
      }).join("")}
      ${calls.filter(c => rowOf(c, spans) === id).map(c => `<i class="call ${c.ok ? "" : "bad"}" style="left:${Math.min(100, (c.t / end) * 100)}%"></i>`).join("")}
      </div></div>`).join("")}</div>
      <div class="axis"><div></div><div>${ticks.map(t => `<span style="left:${(t / end) * 100}%">${clock(t)}</span>`).join("")}</div></div>
      <div class="keyline"><span><i></i>agent at work</span><span><i class="s2"></i>revising the paper</span>${calls.length ? '<span><i class="dot"></i>one call to a model</span>' : ""}</div>`;
  }

  /* Runs saved before start times were recorded only have the length of each stage. The order is fixed by the graph,
     so the score can still be drawn; review rounds then share their time equally. */
  function spansOf(t) {
    if (t.spans?.length) return t.spans;
    const st = t.stages || {}, sec = n => st[n]?.seconds || 0, out = [];
    let at = 0;
    const add = (stage, seconds, move = true) => { if (seconds) out.push({ stage, start: at, seconds }); if (move) at += seconds; };
    add("outline", sec("outline"));
    add("plotting", sec("plotting"), false); add("literature", sec("literature"), false);
    at += Math.max(sec("plotting"), sec("literature"));
    add("writing", sec("writing")); add("review_initial", sec("review_initial"));
    const n = st.refine?.runs || 0, m = st.review_candidate?.runs || n;
    for (let i = 0; i < n; i++) { add("refine", sec("refine") / n); if (i < m) add("review_candidate", sec("review_candidate") / m); }
    add("finalize", sec("finalize"));
    return out;
  }

  window.Charts = { hbar, pairs, line, score, spansOf, fmt, esc, clock };
})();
