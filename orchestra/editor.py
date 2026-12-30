"""Checks a finished draft as one document, and fixes what is wrong with small, safe edits.

Sections are written one at a time, so a paper can disagree with itself: a number is counted in one place and left
out in another, a claim about a cited paper goes further than its abstract, a figure is never mentioned. The editor
reads the whole draft and answers with find-and-replace edits. Plain code then decides which edits are allowed, so
the editor cannot add a number, a citation or a result that is not in the author's own material.
"""
from __future__ import annotations

import json
import re

from orchestra import facts

NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
CITE_RE = re.compile(r"\\[Cc]ite[a-z]*\*?(?:\[[^\]]*\]){0,2}\{([^}]*)\}")
OWN_SECTIONS = ("abstract", "method", "experiments", "conclusion")  # these describe our own work and numbers


def numbers(text: str) -> set[str]:
    """Every number as plain text; 75.60 and 75.6 count as the same number."""
    return {str(float(n)) if "." in n else n.lstrip("0") or "0" for n in NUM_RE.findall(text or "")}


def cite_keys(text: str) -> set[str]:
    return {k.strip() for m in CITE_RE.finditer(text or "") for k in m.group(1).split(",") if k.strip()}


def parts(draft: dict) -> dict[str, str]:
    return {"abstract": draft.get("abstract", ""), **draft["sections"]}


def check_numbers(draft: dict, source: str) -> dict:
    """Compare every decimal number in our own sections with the author's material.

    found: written there. derived: the gap between two numbers from there (75.6 - 74.3 = 1.3). unknown: neither."""
    known = numbers(source)
    values = sorted({float(k) for k in known if "." in k})
    gaps = {round(abs(a - b), 2) for a in values for b in values}
    found, derived, unknown = set(), set(), {}
    for name, text in parts(draft).items():
        if name not in OWN_SECTIONS:
            continue
        clean = re.sub(r"\\(?:includegraphics|vspace|hspace|setlength|vskip|resizebox)[^\n]*", " ", text or "")
        clean = re.sub(r"\d*\.?\d+\s*\\(?:linewidth|textwidth|columnwidth)", " ", clean)
        for n in {n for n in numbers(clean) if "." in n}:
            if n in known:
                found.add(n)
            elif round(float(n), 2) in gaps:
                derived.add(n)
            else:
                unknown.setdefault(n, []).append(name)
    return {"found": len(found), "derived": len(derived), "unknown": unknown}


def check_labels(draft: dict) -> list[str]:
    """References that point nowhere, and figures or tables the text never mentions."""
    text = "\n".join(parts(draft).values())
    labels = set(re.findall(r"\\label\{([^}]*)\}", text))
    refs = {r.strip() for m in re.findall(r"\\(?:c?ref|autoref|eqref|Cref)\{([^}]*)\}", text) for r in m.split(",")}
    out = [f"\\ref{{{r}}} points to a label that does not exist" for r in sorted(refs - labels)]
    out += [f"{x} is never mentioned in the text" for x in sorted(labels - refs) if x.startswith(("fig:", "tab:"))]
    return out


REF_RE = re.compile(r"\\(?:c?ref|autoref|eqref|Cref)\{([^}]*)\}")


def add_equation_labels(draft: dict) -> list[str]:
    """A model often points to "eq:route" but forgets the label, and the PDF then shows "??". Put the label on the equation
    it means: the closest one without a label before the first mention, or else the first one after it. Changes the draft."""
    added = []
    for name, text in list(draft["sections"].items()):
        have = set(re.findall(r"\\label\{([^}]*)\}", "\n".join(parts(draft).values())))
        wanted = dict.fromkeys(m.group(1).strip() for m in REF_RE.finditer(text or "")
                               if m.group(0).startswith("\\eqref") or m.group(1).strip().startswith("eq"))
        for ref in [r for r in wanted if r not in have and "," not in r]:
            free = [m for m in re.finditer(r"\\begin\{equation\}.*?\\end\{equation\}", text, re.S) if "\\label{" not in m.group()]
            at = next(m.start() for m in REF_RE.finditer(text) if m.group(1).strip() == ref)
            before, after = [m for m in free if m.start() < at], [m for m in free if m.start() >= at]
            if before or after:
                eq = before[-1] if before else after[0]
                pos = eq.start() + len("\\begin{equation}")
                text = text[:pos] + f"\\label{{{ref}}}" + text[pos:]
                added.append(ref)
        draft["sections"][name] = text
    return added


def apply_edits(draft: dict, edits: list, valid_keys: set[str], source: str, strict: bool = True) -> tuple[dict, list, list]:
    """Return (new draft, applied, rejected). An edit is used only if it passes every check below."""
    new = {"abstract": draft.get("abstract", ""), "sections": dict(draft["sections"])}
    known, applied, rejected = numbers(source), [], []

    def problem(e, text):
        find, rep = str(e.get("find") or ""), str(e.get("replace") or "")
        if len(find) < 12:
            return "too short to place safely"
        if text.count(find) != 1:
            return "text not found exactly once"
        if find == rep:
            return "no change"
        if cite_keys(rep) - valid_keys - cite_keys(find):
            return "adds an unknown citation"
        if strict and numbers(CITE_RE.sub("", rep)) - numbers(find) - known:
            return "adds a number that is not in the author's material"
        for token in ("\\label{", "\\includegraphics", "\\begin{", "\\end{"):
            if find.count(token) != rep.count(token):
                return "changes the LaTeX structure"
        if rep.count("{") - rep.count("}") != find.count("{") - find.count("}"):
            return "unbalanced braces"
        return ""

    for e in edits or []:
        if not isinstance(e, dict):
            continue
        sec = str(e.get("section") or "").lower().replace(" ", "_")
        everything = parts(new)
        if sec not in everything or str(e.get("find") or "") not in everything[sec]:
            sec = next((s for s, t in everything.items() if e.get("find") and str(e["find"]) in t), sec)
        why = problem(e, everything.get(sec, ""))
        if why:
            rejected.append({**e, "why": why})
            continue
        text = everything[sec].replace(str(e["find"]), str(e["replace"]))
        if sec == "abstract":
            new["abstract"] = text
        else:
            new["sections"][sec] = text
        applied.append({**e, "section": sec})
    return new, applied, rejected


FORMAT = ('Return JSON {"edits": [{"section": "abstract|introduction|related_work|method|experiments|conclusion", '
          '"problem": "short reason", "find": "exact text copied from the paper, one or two sentences, occurring only '
          'once", "replace": "the corrected text"}]}. Copy "find" character for character, with its LaTeX. Keep edits '
          'small. If something needs no change, leave it out. At most 15 edits.')


def correct_tables(ctx, draft: dict) -> list[str]:
    """Numbers that slipped into another row or column go back to the value of the log. Changes the draft."""
    notes = []
    for name, text in draft["sections"].items():
        draft["sections"][name], found = facts.fix_tables(text, ctx.exp_log)
        notes += found
    if notes:
        ctx.log(f"   [check] {len(notes)} table values were in the wrong place and are corrected: {'; '.join(notes[:4])}"
                + (" ..." if len(notes) > 4 else ""))
        ctx.state["table_fixes"] = ctx.state.get("table_fixes", 0) + len(notes)
    return notes


class Editor:
    def run(self, ctx, draft: dict, papers: list[dict]) -> dict:
        source = ctx.idea + "\n" + ctx.exp_log + "\n" + ctx.guidelines
        keys = {p["bibkey"] for p in papers}
        report = {"applied": [], "rejected": []}
        correct_tables(ctx, draft)
        added = add_equation_labels(draft)
        if added:
            ctx.log(f"   [edit] put the missing label on {len(added)} equation(s): {', '.join(added)}")
        for name, prompt in (("consistency", self._consistency(ctx, draft, source)),
                             ("citations", self._citations(draft, papers))):
            if not prompt:
                continue
            try:
                res = ctx.llms["editor"].chat_json(prompt, temperature=0.1, max_tokens=12000,
                                                   system="You are a careful technical editor. You only fix real mistakes.")
            except Exception as e:  # the paper is complete without this pass
                ctx.log(f"   [edit] {name} check skipped: {str(e)[:80]}")
                continue
            edits = res.get("edits") if isinstance(res, dict) else res
            draft, ok, bad = apply_edits(draft, edits if isinstance(edits, list) else [], keys, source,
                                         strict=name == "consistency")
            report["applied"] += [{**e, "check": name} for e in ok]
            report["rejected"] += [{**e, "check": name} for e in bad]
            ctx.log(f"   [edit] {name}: {len(ok)} fixes applied, {len(bad)} refused by the safety checks")
        report["numbers"] = check_numbers(draft, source)
        report["labels"] = check_labels(draft)
        ctx.state["edit_report"] = report
        return draft

    @staticmethod
    def _consistency(ctx, draft, source) -> str:
        nums, labels = check_numbers(draft, source), check_labels(draft)
        flags = [f"The number {n} ({', '.join(s)}) is not in the author's material: remove it, or correct it if it was "
                 "miscopied. Leave it if it is a correct calculation." for n, s in list(nums["unknown"].items())[:20]]
        flags += labels[:10]
        g = facts.gains(ctx.exp_log, ctx.idea, ctx.state.get("method_name", ""))
        flags += [f"{k}: {w}" for k, v in parts(draft).items() for w in facts.wrong_gains(v, g)][:12]
        body = "\n\n".join(f"### {k}\n{v}" for k, v in parts(draft).items())
        return f"""## AUTHOR'S MATERIAL (the only source of truth for our own work)
{source}
{facts.gains_block(ctx.exp_log, ctx.idea, ctx.state.get('method_name', ''))}## PAPER DRAFT
{body}
## PROBLEMS FOUND BY AUTOMATIC CHECKS
{chr(10).join('- ' + f for f in flags) or '- none'}

Read the draft as one document and fix these kinds of mistakes:
1. Two places that disagree (what is counted in a budget, a setting, a symbol with two meanings, a claim the
   limitations take back).
2. A claim about our own work that the author's material does not support: an invented detail, a cause stated as fact
   that was never measured (say "one possible reason is"), "significant" without a test, or "all tasks" when one failed.
3. A technical statement that is wrong in general, such as the wrong cost of an operation.
4. Text cut off in the middle of a sentence, or a sentence repeated in two sections.
5. The problems found by the automatic checks.
Never add results, numbers or citations. {FORMAT}"""

    @staticmethod
    def _citations(draft, papers) -> str:
        text = {s: draft["sections"].get(s, "") for s in ("introduction", "related_work", "method")}
        used = cite_keys("\n".join(text.values()))
        refs = "\n".join(f"{p['bibkey']}: {p['title']} ({p.get('year')}) -- {(p.get('abstract') or '')[:450]}"
                         for p in papers if p["bibkey"] in used)
        if not refs:
            return ""
        body = "\n\n".join(f"### {k}\n{v}" for k, v in text.items())
        return f"""## CITED PAPERS (key: title (year) -- start of the abstract)
{refs}
## TEXT
{body}

Check every sentence that cites a paper against that paper's abstract. Report only clear mistakes: the paper is about
something else, the sentence credits it with a result or method it does not have, or a different key from the list fits
the claim. Fix by correcting the claim or by swapping or removing the key. If the abstract is not enough to judge,
leave the sentence alone. {FORMAT}"""


def save_report(ctx, version: str) -> None:
    rep = ctx.state.pop("edit_report", None)
    if rep:
        d = ctx.out / "edits"
        d.mkdir(exist_ok=True)
        (d / f"edits_{version}.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
