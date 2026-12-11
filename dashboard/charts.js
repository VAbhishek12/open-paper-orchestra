/* Tiny dependency-free SVG charts with hover tooltips.
   Colors come from CSS custom properties (validated categorical / sequential palette). */
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const tip = () => document.getElementById("tip");
  const el = (name, attrs = {}, parent) => {
    const e = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (parent) parent.appendChild(e);
    return e;
  };
  const fmt = (v, d = 0) => (v == null || isNaN(v) ? "–" : Number(v).toLocaleString(undefined, { maximumFractionDigits: d }));

  function showTip(evt, html) {
    const t = tip();
    t.innerHTML = html;
    t.style.display = "block";
    const x = Math.min(evt.clientX + 14, window.innerWidth - t.offsetWidth - 8);
    const y = Math.min(evt.clientY + 14, window.innerHeight - t.offsetHeight - 8);
    t.style.left = x + "px";
    t.style.top = y + "px";
  }
  function hideTip() { tip().style.display = "none"; }

  // rounded-end bar path anchored square on the baseline
  function barPath(x, y, w, h, horizontal) {
    const r = Math.min(4, horizontal ? h / 2 : w / 2, horizontal ? w : h);
    if (w <= 0 || h <= 0) return "";
    if (horizontal) // baseline on the left
      return `M${x},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h - r} Q${x + w},${y + h} ${x + w - r},${y + h} H${x} Z`;
    return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
  }

  function niceMax(v) {
    if (!v || v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
    return 10 * p;
  }
  // how many steps to split 0..max into so every tick is a round number (50 -> 5 steps of 10, 20 -> 4 of 5)
  function ticksFor(max) {
    for (const n of [5, 4, 6, 3]) {
      const step = max / n, p = Math.pow(10, Math.floor(Math.log10(step)));
      if ([1, 2, 2.5, 5, 10].some(m => Math.abs(step - m * p) < 1e-9 * max)) return n;
    }
    return 4;
  }

  /* Horizontal bars, one series. data: [{label, value, tip?}] */
  function hbar(container, data, opts = {}) {
    container.innerHTML = "";
    if (!data.length) { container.innerHTML = '<p class="muted">No data.</p>'; return; }
    const W = 440, rowH = 26, gap = 8, left = opts.left || 110, right = 64;
    const H = data.length * (rowH + gap) + 24;
    const max = opts.max || niceMax(Math.max(...data.map(d => d.value || 0)));
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.title || "bar chart" });
    const sx = v => ((W - left - right) * (v || 0)) / max;
    const nt = opts.ticks || ticksFor(max);
    for (let i = 0; i <= nt; i++) {
      const x = left + ((W - left - right) * i) / nt;
      el("line", { x1: x, x2: x, y1: 0, y2: H - 20, class: i ? "gridline" : "baseline" }, svg);
      el("text", { x, y: H - 6, "text-anchor": "middle" }, svg).textContent = fmt((max * i) / nt, opts.decimals || 0);
    }
    data.forEach((d, i) => {
      const y = i * (rowH + gap);
      const fill = d.color || opts.color || "var(--series-1)";
      el("text", { x: left - 8, y: y + rowH / 2 + 4, "text-anchor": "end" }, svg).textContent = d.label;
      el("path", { d: barPath(left, y, Math.max(sx(d.value), d.value ? 2 : 0), rowH, true), fill }, svg);
      el("text", { x: left + sx(d.value) + 6, y: y + rowH / 2 + 4, class: "val" }, svg).textContent =
        fmt(d.value, opts.decimals || 0) + (opts.unit || "");
      const hit = el("rect", { x: 0, y: y - gap / 2, width: W, height: rowH + gap, class: "hit" }, svg);
      hit.addEventListener("mousemove", e => showTip(e, d.tip || `${d.label}: <b>${fmt(d.value, opts.decimals || 0)}${opts.unit || ""}</b>`));
      hit.addEventListener("mouseleave", hideTip);
    });
    container.appendChild(svg);
  }

  /* Vertical grouped bars. categories: [..], series: [{name, values:[..]}] (<= 3 series) */
  function grouped(container, categories, series, opts = {}) {
    container.innerHTML = "";
    const colors = ["var(--series-1)", "var(--series-2)", "var(--series-3)"];
    if (series.length > 1) {
      const lg = document.createElement("div");
      lg.className = "legend";
      lg.innerHTML = series.map((s, i) => `<span><i style="background:${colors[i]}"></i>${s.name}</span>`).join("");
      container.appendChild(lg);
    }
    const W = 440, H = 230, left = 34, bottom = 36, top = 10;
    const max = opts.max || niceMax(Math.max(...series.flatMap(s => s.values)));
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.title || "grouped bar chart" });
    const ih = H - bottom - top, iw = W - left - 8;
    const nt = opts.ticks || ticksFor(max);
    for (let i = 0; i <= nt; i++) {
      const y = top + ih - (ih * i) / nt;
      el("line", { x1: left, x2: W - 8, y1: y, y2: y, class: i ? "gridline" : "baseline" }, svg);
      el("text", { x: left - 6, y: y + 4, "text-anchor": "end" }, svg).textContent = fmt((max * i) / nt, opts.decimals || 0);
    }
    const gw = iw / categories.length, pad = gw * 0.22, bw = (gw - 2 * pad - 2 * (series.length - 1)) / series.length;
    categories.forEach((c, ci) => {
      const gx = left + ci * gw;
      el("text", { x: gx + gw / 2, y: H - bottom + 16, "text-anchor": "middle" }, svg).textContent = c;
      series.forEach((s, si) => {
        const v = s.values[ci] || 0, h = (ih * v) / max, x = gx + pad + si * (bw + 2);
        el("path", { d: barPath(x, top + ih - h, bw, h, false), fill: colors[si] }, svg);
      });
      const hit = el("rect", { x: gx, y: top, width: gw, height: ih, class: "hit" }, svg);
      hit.addEventListener("mousemove", e => showTip(e, `<div>${c}</div>` +
        series.map((s, si) => `<div><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${colors[si]};margin-right:6px"></i>${s.name}: <b>${fmt(s.values[ci], opts.decimals || 0)}</b></div>`).join("")));
      hit.addEventListener("mouseleave", hideTip);
    });
    container.appendChild(svg);
  }

  /* Single-series line with markers. points: [{label, value}] */
  function line(container, points, opts = {}) {
    container.innerHTML = "";
    if (!points.length) { container.innerHTML = '<p class="muted">No data.</p>'; return; }
    const W = 440, H = 200, left = 34, bottom = 30, top = 14, right = 20;
    const max = opts.max || niceMax(Math.max(...points.map(p => p.value)));
    const min = opts.min || 0;
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.title || "line chart" });
    const ih = H - bottom - top, iw = W - left - right;
    const sx = i => left + (points.length === 1 ? iw / 2 : (iw * i) / (points.length - 1));
    const sy = v => top + ih - (ih * (v - min)) / (max - min);
    const nt = opts.ticks || ticksFor(max - min);
    for (let i = 0; i <= nt; i++) {
      const v = min + ((max - min) * i) / nt, y = sy(v);
      el("line", { x1: left, x2: W - right, y1: y, y2: y, class: i ? "gridline" : "baseline" }, svg);
      el("text", { x: left - 6, y: y + 4, "text-anchor": "end" }, svg).textContent = fmt(v, opts.decimals || 0);
    }
    el("polyline", { points: points.map((p, i) => `${sx(i)},${sy(p.value)}`).join(" "), fill: "none",
      stroke: "var(--series-1)", "stroke-width": 2, "stroke-linejoin": "round" }, svg);
    points.forEach((p, i) => {
      el("circle", { cx: sx(i), cy: sy(p.value), r: 5, fill: "var(--series-1)", stroke: "var(--surface-1)", "stroke-width": 2 }, svg);
      el("text", { x: sx(i), y: H - bottom + 18, "text-anchor": "middle" }, svg).textContent = p.label;
      const hit = el("rect", { x: sx(i) - 24, y: top, width: 48, height: ih, class: "hit" }, svg);
      hit.addEventListener("mousemove", e => showTip(e, p.tip || `${p.label}: <b>${fmt(p.value, opts.decimals || 1)}</b>`));
      hit.addEventListener("mouseleave", hideTip);
    });
    // direct label on the last point only
    const last = points[points.length - 1];
    el("text", { x: sx(points.length - 1) + 8, y: sy(last.value) - 8, class: "val" }, svg).textContent = fmt(last.value, opts.decimals || 1);
    container.appendChild(svg);
  }

  /* Ordinal funnel: stages with a light->dark blue ramp. stages: [{label, value}] */
  function funnel(container, stages, opts = {}) {
    const ramp = ["var(--seq-250)", "var(--seq-350)", "var(--seq-450)", "var(--seq-600)"];
    hbar(container, stages.map((s, i) => ({ ...s, color: ramp[Math.min(i, ramp.length - 1)],
      tip: `${s.label}: <b>${fmt(s.value)}</b>` + (i && stages[0].value ? ` (${Math.round((100 * s.value) / stages[0].value)}% of first stage)` : "") })),
      { left: 150, ...opts });
  }

  window.Charts = { hbar, grouped, line, funnel, fmt };
})();
