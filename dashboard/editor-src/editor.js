/* The editor window: CodeMirror 6 for the text, Yjs so that many people can type in it together. */
import { autocompletion } from "@codemirror/autocomplete";
import { HighlightStyle, StreamLanguage, syntaxHighlighting } from "@codemirror/language";
import { stex } from "@codemirror/legacy-modes/mode/stex";
import { lintGutter, setDiagnostics } from "@codemirror/lint";
import { openSearchPanel } from "@codemirror/search";
import { Compartment, EditorState, Prec, StateEffect, StateField } from "@codemirror/state";
import { Decoration, EditorView, keymap } from "@codemirror/view";
import { tags as t } from "@lezer/highlight";
import { basicSetup } from "codemirror";
import { yCollab, yUndoManagerKeymap } from "y-codemirror.next";
import * as awarenessProtocol from "y-protocols/awareness";
import * as syncProtocol from "y-protocols/sync";
import * as decoding from "lib0/decoding";
import * as encoding from "lib0/encoding";
import * as Y from "yjs";

const SYNC = 0, AWARENESS = 1;
const colors = HighlightStyle.define([
  { tag: [t.tagName, t.keyword], color: "var(--ed-cmd)" }, { tag: t.comment, color: "var(--ed-comment)", fontStyle: "italic" },
  { tag: [t.atom, t.number, t.string], color: "var(--ed-arg)" }, { tag: [t.bracket, t.special(t.variableName)], color: "var(--ed-math)" },
]);
const theme = EditorView.theme({
  "&": { height: "100%", fontSize: "13.5px", backgroundColor: "var(--card)", color: "var(--ink)" },
  ".cm-scroller": { fontFamily: "ui-monospace, 'Cascadia Code', Consolas, Menlo, monospace", lineHeight: "1.65" },
  ".cm-gutters": { backgroundColor: "var(--card)", color: "var(--soft)", border: "none", borderRight: "1px solid var(--line)" },
  ".cm-activeLine": { backgroundColor: "transparent" }, ".cm-activeLineGutter": { backgroundColor: "var(--ed-line)" },
  ".cm-cursor": { borderLeftColor: "var(--ink)", borderLeftWidth: "2px" },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection": { backgroundColor: "var(--ed-select) !important" },
  "&.cm-focused": { outline: "none" },
  ".cm-panels": { backgroundColor: "var(--card)", color: "var(--ink)", borderColor: "var(--line)" },
  ".cm-tooltip": { backgroundColor: "var(--card)", color: "var(--ink)", border: "1px solid var(--line)", borderRadius: "8px", overflow: "hidden" },
  ".cm-tooltip-autocomplete ul li[aria-selected]": { backgroundColor: "var(--brand)", color: "#fff" },
  ".cm-ySelectionInfo": { fontFamily: "inherit", fontSize: "11px", padding: "1px 5px", borderRadius: "4px", opacity: 1, top: "-1.5em" },
  ".cm-suggest": { backgroundColor: "var(--ed-suggest)", borderBottom: "2px solid var(--amber)" },
  ".cm-spot": { backgroundColor: "var(--spot)", color: "#111", borderRadius: "3px", boxShadow: "0 0 0 2px var(--spot)" },
});

/* the places the agent wants to change are marked in the text */
const setMarks = StateEffect.define();
const marks = StateField.define({
  create: () => Decoration.none,
  update(v, tr) { v = v.map(tr.changes); for (const e of tr.effects) if (e.is(setMarks)) v = e.value; return v; },
  provide: f => EditorView.decorations.from(f),
});
/* the word that was just looked up in the PDF */
const setSpot = StateEffect.define();
const spots = StateField.define({
  create: () => Decoration.none,
  update(v, tr) { v = v.map(tr.changes); for (const e of tr.effects) if (e.is(setSpot)) v = e.value; return v; },
  provide: f => EditorView.decorations.from(f),
});
const COMMANDS = ["section{}", "subsection{}", "paragraph{}", "textbf{}", "emph{}", "citep{}", "citet{}", "cite{}", "ref{}", "eqref{}", "label{}", "caption{}",
  "includegraphics[width=\\linewidth]{}", "footnote{}", "item ", "toprule", "midrule", "bottomrule", "frac{}{}", "mathbf{}", "mathrm{}", "mathcal{}", "sum_{}^{}",
  "begin{equation}\n\n\\end{equation}", "begin{itemize}\n  \\item \n\\end{itemize}", "begin{figure}[t]\n\\centering\n\\includegraphics[width=\\linewidth]{figures/}\n\\caption{}\n\\label{fig:}\n\\end{figure}",
  "begin{table}[t]\n\\centering\n\\caption{}\n\\label{tab:}\n\\begin{tabular}{lcc}\n\\toprule\n\\midrule\n\\bottomrule\n\\end{tabular}\n\\end{table}"];

export function open({ url, name, color, person, onEvent }) {
  const doc = new Y.Doc(), awareness = new awarenessProtocol.Awareness(doc);
  awareness.setLocalStateField("user", { name, color, colorLight: color + "33" });
  let ws, tries = 0, closed = false, epoch = "", view = null, file = "", undo = {}, timer, spotTimer;
  const hosts = new Compartment();
  const send = m => { if (ws?.readyState === 1) ws.send(m); };
  const message = (type, fill) => { const e = encoding.createEncoder(); encoding.writeVarUint(e, type); fill(e); return encoding.toUint8Array(e); };
  const awarenessMessage = ids => message(AWARENESS, e => encoding.writeVarUint8Array(e, awarenessProtocol.encodeAwarenessUpdate(awareness, ids)));

  doc.on("update", (u, origin) => { if (origin !== "server") send(message(SYNC, e => syncProtocol.writeUpdate(e, u))); });
  awareness.on("update", ({ added, updated, removed }, origin) => { if (origin !== "server") send(awarenessMessage([...added, ...updated, ...removed])); });

  function connect() {
    ws = new WebSocket(url); ws.binaryType = "arraybuffer";
    ws.onopen = () => ws.send(JSON.stringify({ type: "hello", name, color, person, epoch, client: doc.clientID }));
    ws.onmessage = ({ data }) => {
      if (typeof data === "string") {
        const ev = JSON.parse(data);
        if (ev.type === "welcome") {
          epoch = ev.epoch; tries = 0;
          send(message(SYNC, e => syncProtocol.writeSyncStep1(e, doc)));
          send(awarenessMessage([doc.clientID]));
        }
        if (ev.type === "left") awarenessProtocol.removeAwarenessStates(awareness, [ev.client], "server");
        onEvent(ev); return;
      }
      const d = decoding.createDecoder(new Uint8Array(data)), type = decoding.readVarUint(d);
      if (type === SYNC) {
        const e = encoding.createEncoder(); encoding.writeVarUint(e, SYNC);
        const kind = syncProtocol.readSyncMessage(d, e, doc, "server");
        if (encoding.length(e) > 1) send(encoding.toUint8Array(e));
        if (kind === 1) onEvent({ type: "ready" });
      } else if (type === AWARENESS) awarenessProtocol.applyAwarenessUpdate(awareness, decoding.readVarUint8Array(d), "server");
    };
    ws.onclose = ev => {
      if (closed) return;
      if (ev.code === 4403 || ev.code === 4404) return onEvent({ type: ev.code === 4403 ? "removed" : "missing" });
      onEvent({ type: "offline" });
      timer = setTimeout(connect, Math.min(1000 * 2 ** tries++, 15000));
    };
  }
  connect();

  const text = f => doc.getText(f);
  const bibKeys = () => { const out = []; for (const f of doc.share.keys()) if (f.endsWith(".bib")) for (const m of text(f).toString().matchAll(/@\w+\s*\{\s*([^,\s]+)\s*,[^@]*?title\s*=\s*[{"]+([^}"]*)/gi)) out.push({ label: m[1], detail: m[2].slice(0, 60) }); return out; };
  function complete(ctx) {
    const line = ctx.state.doc.lineAt(ctx.pos), before = line.text.slice(0, ctx.pos - line.from);
    let m = before.match(/\\[cC]ite\w*\*?(?:\[[^\]]*\])*\{([^}]*,\s*)?([^},]*)$/);
    if (m) return { from: ctx.pos - m[2].length, options: bibKeys(), validFor: /^[^},]*$/ };
    m = before.match(/\\(?:eq|c|C|auto)?ref\{([^}]*)$/);
    if (m) return { from: ctx.pos - m[1].length, options: [...new Set([...ctx.state.doc.toString().matchAll(/\\label\{([^}]*)\}/g)].map(x => x[1]))].map(label => ({ label })), validFor: /^[^}]*$/ };
    m = before.match(/\\([a-zA-Z]*)$/);
    if (!m) return null;
    return { from: ctx.pos - m[1].length, validFor: /^[a-zA-Z]*$/, options: COMMANDS.map(c => ({ label: c.split("\n")[0], apply: (v, _c, from, to) => {
      const at = c.indexOf("{}") >= 0 ? c.indexOf("{}") + 1 : c.includes("\n\n") ? c.indexOf("\n\n") + 1 : c.length;
      v.dispatch({ changes: { from, to, insert: c }, selection: { anchor: from + at } }); } })) };
  }

  return {
    doc, client: doc.clientID,
    show(el, f, { readOnly = false, onSave, onSelect, onPoint } = {}) {
      view?.destroy(); file = f;
      const y = text(f); undo[f] ??= new Y.UndoManager(y);
      view = new EditorView({ parent: el, state: EditorState.create({ doc: y.toString(), extensions: [
        Prec.highest(keymap.of([{ key: "Mod-s", preventDefault: true, run: () => { onSave?.(); return true; } }, { key: "Mod-Enter", run: () => { onSave?.(); return true; } }, ...yUndoManagerKeymap])),
        basicSetup, EditorView.lineWrapping, StreamLanguage.define(stex), syntaxHighlighting(colors), theme, marks, spots, lintGutter(),
        EditorView.domEventHandlers({ click: (_e, v) => { if (v.state.selection.main.empty) onPoint?.(this.place()); } }),
        autocompletion({ override: [complete] }), EditorView.contentAttributes.of({ "aria-label": `Text of ${f}`, spellcheck: "true" }),
        hosts.of(EditorState.readOnly.of(readOnly)), yCollab(y, awareness, { undoManager: undo[f] }),
        EditorView.updateListener.of(u => { if (u.selectionSet || u.docChanged) onSelect?.(this.selection()); }),
      ] }) });
      return view;
    },
    file: () => file,
    text: f => text(f || file).toString(),
    selection() { const s = view.state.selection.main; return { text: view.state.sliceDoc(s.from, s.to), from: s.from, to: s.to, line: view.state.doc.lineAt(s.head).number }; },
    place() { const at = view.state.selection.main.head, l = view.state.doc.lineAt(at); return { file, line: l.number, column: at - l.from }; },
    spot(line, column = 0, length = 0) {
      const d = view.state.doc, l = d.line(Math.max(1, Math.min(line, d.lines))), from = Math.min(l.from + column, l.to), to = Math.min(from + length, d.length);
      view.dispatch({ selection: { anchor: from }, effects: [EditorView.scrollIntoView(from, { y: "center" }), setSpot.of(to > from ? Decoration.set([Decoration.mark({ class: "cm-spot" }).range(from, to)]) : Decoration.none)] });
      view.focus();
      clearTimeout(spotTimer); const v = view; spotTimer = setTimeout(() => { if (v === view) v.dispatch({ effects: setSpot.of(Decoration.none) }); }, 4000);
    },
    insert(str) { const s = view.state.selection.main; view.dispatch({ changes: { from: s.from, to: s.to, insert: str }, selection: { anchor: s.from + str.length }, scrollIntoView: true }); view.focus(); },
    goto(line, column = 0, length = 0) {
      const l = view.state.doc.line(Math.max(1, Math.min(line, view.state.doc.lines))), at = Math.min(l.from + column, l.to);
      view.dispatch({ selection: { anchor: at, head: Math.min(at + length, view.state.doc.length) }, effects: EditorView.scrollIntoView(at, { y: "center" }) }); view.focus();
    },
    find(str) { const i = view.state.doc.toString().indexOf(str); if (i < 0) return false; view.dispatch({ selection: { anchor: i, head: i + str.length }, effects: EditorView.scrollIntoView(i, { y: "center" }) }); view.focus(); return true; },
    search() { openSearchPanel(view); },
    undo() { undo[file]?.undo(); }, redo() { undo[file]?.redo(); },
    mark(list) {
      const all = view.state.doc.toString(), r = [];
      for (const s of list) { const i = all.indexOf(s); if (i >= 0 && s) r.push(Decoration.mark({ class: "cm-suggest" }).range(i, i + s.length)); }
      view.dispatch({ effects: setMarks.of(Decoration.set(r, true)) });
    },
    problems(list) {
      view.dispatch(setDiagnostics(view.state, list.filter(e => e.line && e.line <= view.state.doc.lines).map(e => {
        const l = view.state.doc.line(e.line); return { from: l.from, to: l.to, severity: e.warning ? "warning" : "error", message: e.message };
      })));
    },
    setName(n) { name = n; awareness.setLocalStateField("user", { name, color, colorLight: color + "33" }); },
    close() { closed = true; clearTimeout(timer); clearTimeout(spotTimer); awarenessProtocol.removeAwarenessStates(awareness, [doc.clientID], "local"); view?.destroy(); ws?.close(); doc.destroy(); },
  };
}
